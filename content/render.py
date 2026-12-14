"""Turning content into what is actually sent.

One function feeds the editor canvas, test sends and real sends, so they cannot
drift apart (spec section 9):

    render_email(content, context, message_type=..., ...) -> RenderedEmail
    render_notification(content, context, ...)            -> RenderedNotification

`context` is a plain dict. Visual blocks use {name} and {dotted.name}
placeholders; HTML mode uses sandboxed Jinja ({{ person.first_name }},
{% for item in order.items %}). Build the context with build_context().
"""
import html as html_lib
import re
from dataclasses import dataclass, field

from django.conf import settings
from django.utils import translation
from django.utils.translation import gettext as _
from jinja2 import Undefined, nodes
from jinja2.sandbox import SandboxedEnvironment

from core.models import Language, Organization

EMAIL_WIDTH = 600
ACCENT = "#0B7A85"
INK = "#1B1F2A"
MUTED = "#5B6170"
FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
SERIF = "Georgia,'Times New Roman',serif"
CARD = "#DDF0F1"
BANNER = "#1F4A3A"
BANNER_ACCENT = "#F2A93B"
CHIP = "#FBF6EE"
HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")

PLACEHOLDER_RE = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*)\}")
CAMPAIGN_PLACEHOLDERS = {
    "first_name": "first name",
    "last_name": "last name",
    "preferences_link": "preferences link",
}
BLOCK_TYPES = ["heading", "text", "image", "button", "card", "banner", "date", "chips", "divider", "repeat", "html"]


@dataclass
class RenderedEmail:
    subject: str
    html: str
    text: str
    preview_text: str = ""
    warnings: list = field(default_factory=list)


@dataclass
class RenderedNotification:
    text: str  # as written, placeholders filled (*bold*, _italic_, [label](url))
    telegram_html: str  # for Telegram's HTML parse mode
    push_body: str  # marks stripped, one line, at most 150 characters
    button_label: str = ""
    button_url: str = ""
    image_url: str = ""
    warnings: list = field(default_factory=list)


# --------------------------------------------------------------------------- context

def build_context(person=None, data=None, links=None, language=None):
    """The values placeholders can use.

    person:   a Person (or None for previews)
    data:     what a building sent with an app message ({"order": {...}}). Its optional "by_language"
              ({"uk": {...}, "en": {...}}) holds values written per language: the reader's language (else the
              default one) is laid over the rest, so a campaign to many languages can carry translated dates and words.
    links:    {"preferences": url, "unsubscribe": url, "telegram": url}
    language: the language the message is written in (else the person's)
    """
    links = links or {}
    ctx = dict(data or {})
    by_language = ctx.pop("by_language", None)
    if isinstance(by_language, dict) and by_language:
        code = language or (person.language_code if person else None) or Language.default_code()
        chosen = by_language.get(code) or by_language.get(Language.default_code()) or next(iter(by_language.values()))
        if isinstance(chosen, dict):
            ctx.update(chosen)
    p = {
        "id": person.public_id if person and person.pk else "",
        "first_name": person.first_name if person else "",
        "last_name": person.last_name if person else "",
        "email": (person.email or "") if person else "",
        "language": person.language_code if person else Language.default_code(),
    }
    ctx.setdefault("person", p)
    ctx.setdefault("first_name", p["first_name"])
    ctx.setdefault("last_name", p["last_name"])
    ctx.setdefault("preferences_link", links.get("preferences", ""))
    ctx["_links"] = links
    return ctx


def sample_context(variables, links=None):
    """A context filled with a template's sample values ("Sample order" preview)."""
    data = {}
    for path, spec in (variables or {}).items():
        spec = spec or {}
        if "list" in spec:
            fields = list((spec.get("list") or {}).keys())
            value = spec.get("sample") or [{f: f"{f} {n}" for f in fields} for n in (1, 2)]
        else:
            value = spec.get("sample", "")
        _set_path(data, path, value)
    ctx = build_context(None, data, links or {"preferences": "#", "unsubscribe": "#"})
    ctx.update({"first_name": ctx.get("first_name") or "Olena", "last_name": ctx.get("last_name") or "Kovalenko"})
    ctx["person"].update({"first_name": ctx["first_name"], "last_name": ctx["last_name"]})
    return ctx


def _set_path(data, path, value):
    parts = path.split(".")
    for part in parts[:-1]:
        data = data.setdefault(part, {})
        if not isinstance(data, dict):
            return
    data[parts[-1]] = value


def lookup(context, path):
    """Dotted lookup; returns (value, found)."""
    value = context
    for part in path.split("."):
        if isinstance(value, dict) and part in value:
            value = value[part]
        else:
            return "", False
    return value, True


# --------------------------------------------------------------------------- placeholders and inline marks

def fill_placeholders(text, context, warnings=None, labels=None, mode="fill"):
    """Replace {name} placeholders in plain text.

    mode "fill": the value; an empty value renders as nothing and swallows one
                 adjacent space or comma.
    mode "tags": a marker the HTML step turns into an orange tag with the label.
    """
    if not text:
        return ""

    out = []
    pos = 0
    for m in PLACEHOLDER_RE.finditer(text):
        out.append(text[pos:m.start()])
        pos = m.end()
        name = m.group(1)
        if mode == "tags":
            label = (labels or {}).get(name) or name.split(".")[-1].replace("_", " ")
            out.append(f"\x00{label}\x01")
            continue
        value, found = lookup(context, name)
        if not found and warnings is not None:
            warnings.append(f"Unknown variable {name}")
        value = "" if value is None or isinstance(value, (dict, list)) else str(value)
        if value == "":
            # Swallow one adjacent space or comma: "Hi {first_name}," -> "Hi,"
            if out and out[-1].endswith(" "):
                out[-1] = out[-1][:-1]
            elif text[pos:pos + 1] in (" ", ","):
                pos += 1
        out.append(value)
    out.append(text[pos:])
    return "".join(out)


_LINK_RE = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
_BOLD_RE = re.compile(r"(?<![\w*])\*(?!\s)([^*\n]+?)(?<!\s)\*(?![\w*])")
_ITALIC_RE = re.compile(r"(?<![\w_])_(?!\s)([^_\n]+?)(?<!\s)_(?![\w_])")
_TAG_RE = re.compile("\x00([^\x01]*)\x01")
_BARE_URL_RE = re.compile(r"(?<![\w/(\x02])https?://[^\s<>\x02\x03]+")


def stash_bare(match, links):
    url = match.group(0)
    trail = ""
    while url and url[-1] in ".,;:!?)'\"":  # sentence punctuation after an address isn't part of it
        trail = url[-1] + trail
        url = url[:-1]
    links.append((url, url))
    return f"\x02{len(links) - 1}\x03{trail}"
_SAFE_SCHEMES = ("http://", "https://", "mailto:", "tel:", "#", "/")


def safe_url(url):
    url = (url or "").strip()
    return url if url.lower().startswith(_SAFE_SCHEMES) else ""


def inline_html(text, track=None, link_style="", tag_html=None):
    """Escape text and apply *bold*, _italic_ and [label](url)."""
    links = []

    def stash(m):
        links.append((m.group(1), m.group(2)))
        return f"\x02{len(links) - 1}\x03"

    text = _LINK_RE.sub(stash, text or "")
    # A bare web address (as people type them in a message) becomes a link too.
    text = _BARE_URL_RE.sub(lambda m: stash_bare(m, links), text)
    out = html_lib.escape(text, quote=False)
    out = _BOLD_RE.sub(r"<strong>\1</strong>", out)
    out = _ITALIC_RE.sub(r"<em>\1</em>", out)

    def unstash(m):
        label, url = links[int(m.group(1))]
        url = safe_url(url)
        if not url:
            return html_lib.escape(label)
        if track:
            url = track(url)
        return f'<a href="{html_lib.escape(url)}"{link_style}>{html_lib.escape(label)}</a>'

    out = re.sub("\x02(\\d+)\x03", unstash, out)
    tag = tag_html or (lambda label: f'<span class="po-var" style="display:inline-block;padding:1px 8px;border-radius:8px;background:#FFEADB;color:#94461A;font-weight:600;font-size:.92em;white-space:nowrap">{html_lib.escape(label)}</span>')
    return _TAG_RE.sub(lambda m: tag(m.group(1)), out)


def strip_marks(text):
    """Plain text: marks removed, links shown as "label (url)"."""
    text = _LINK_RE.sub(lambda m: f"{m.group(1)} ({m.group(2)})", text or "")
    text = _BOLD_RE.sub(r"\1", text)
    text = _ITALIC_RE.sub(r"\1", text)
    return _TAG_RE.sub(lambda m: m.group(1), text)


# --------------------------------------------------------------------------- blocks -> email HTML

def _paragraphs(text):
    return [p for p in re.split(r"\n\s*\n", text.strip())] if text and text.strip() else []


def colour(value, default):
    """value when it is a #rrggbb colour, else default."""
    return value if HEX_RE.match(value or "") else default


def _rgb(value):
    return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))


def ink_on(background):
    """Text colour that reads on background: white on dark colours, ink on light ones."""
    r, g, b = _rgb(background)
    return "#FFFFFF" if (0.299 * r + 0.587 * g + 0.114 * b) < 150 else INK


def mix(a, b, share):
    """a with `share` (0-1) of b mixed in, as #rrggbb (email clients don't all take rgba)."""
    return "#" + "".join(f"{round(x + (y - x) * share):02X}" for x, y in zip(_rgb(a), _rgb(b)))


def font_of(block):
    return SERIF if block.get("font") == "serif" else FONT


def render_block(block, context, *, warnings, labels=None, mode="fill", track=None):
    """One block as email-safe HTML (table rows are added by the caller).

    In tags mode (the editor and HTML mode) the designed blocks carry data-po marks, the block's settings and which
    element holds which field, so content/convert.py can read them back from HTML."""
    kind = block.get("type")
    link_style = f' style="color:{ACCENT}"'
    marks = mode == "tags"

    def fill(value):
        return fill_placeholders(value or "", context, warnings, labels, mode)

    def rich(value):
        return inline_html(fill(value), track, link_style).replace("\n", "<br>")

    def mark(**attrs):
        if not marks:
            return ""
        return "".join(f' data-po{"-" + k.replace("_", "-") if k != "type" else ""}="{html_lib.escape(str(v))}"'
                       for k, v in attrs.items() if v)

    def field(name):
        return f' data-po-field="{name}"' if marks else ""

    if kind == "heading":
        align = block.get("align") if block.get("align") in ("left", "center", "right") else "left"
        styled = any(block.get(k) for k in ("font", "color", "accent", "eyebrow"))
        own = mark(type="heading", align=align, font=block.get("font"), color=block.get("color"),
                   accent=block.get("accent")) if styled else ""
        title = (f'<h1{field("text") if own else ""} style="margin:0;font-family:{font_of(block)};font-size:26px;'
                 f'line-height:1.25;font-weight:700;color:{colour(block.get("color"), INK)};text-align:{align}">'
                 f'{rich(block.get("text"))}</h1>')
        if not (block.get("eyebrow") or "").strip():
            return f'<div{own}>{title}</div>' if own else title
        eyebrow = (f'<div{field("eyebrow")} style="margin:0 0 6px;font-family:{FONT};font-size:13px;font-weight:700;'
                   f'letter-spacing:.08em;text-transform:uppercase;color:{colour(block.get("accent"), ACCENT)};'
                   f'text-align:{align}">{rich(block.get("eyebrow"))}</div>')
        return f'<div{own}>{eyebrow}{title}</div>'
    if kind == "text":
        ink = colour(block.get("color"), INK)
        size = "14px" if block.get("size") == "small" else "16px"
        if marks and (block.get("color") or block.get("size")):
            return (f'<div{mark(type="text", color=block.get("color"), size=block.get("size"))}{field("text")} '
                    f'style="font-family:{FONT};font-size:{size};line-height:1.55;color:{ink}">'
                    f'{"<br><br>".join(rich(p) for p in _paragraphs(block.get("text") or ""))}</div>')
        paras = _paragraphs(fill(block.get("text")))
        return "".join(
            f'<p style="margin:0 0 12px;font-family:{FONT};font-size:{size};line-height:1.55;color:{ink}">'
            f'{inline_html(p, track, link_style).replace(chr(10), "<br>")}</p>' for p in paras
        ) or ""
    if kind == "image":
        src = block.get("src") or ""
        if not src:
            return ""
        if src.startswith("/"):
            src = settings.PUBLIC_URL + src
        img = (f'<img src="{html_lib.escape(src)}" alt="{html_lib.escape(block.get("alt") or "")}" width="536" '
               f'style="display:block;width:100%;max-width:536px;height:auto;border:0;border-radius:12px">')
        href = safe_url(fill(block.get("href") or ""))
        if href:
            href = track(href) if track else href
            return f'<a href="{html_lib.escape(href)}">{img}</a>'
        return img
    if kind == "button":
        href = safe_url(fill(block.get("href") or "")) or "#"
        if track and href != "#":
            href = track(href)
        bg = colour(block.get("color"), ACCENT)
        own = mark(type="button", color=block.get("color"))
        return (f'<table{own} role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td style="border-radius:14px;background:{bg}">'
                f'<a href="{html_lib.escape(href)}"{field("text") if own else ""}{" data-po-href" if own else ""} '
                f'style="display:inline-block;padding:13px 24px;font-family:{FONT};'
                f'font-size:16px;font-weight:600;color:{ink_on(bg)};text-decoration:none;border-radius:14px">'
                f'{rich(block.get("text"))}</a></td></tr></table>')
    if kind == "card":
        bg = colour(block.get("color"), CARD)
        own = mark(type="card", color=block.get("color"))
        ink = ink_on(bg)
        return (f'<table{own} role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td style="background:{bg};border-radius:14px;padding:16px 18px;font-family:{FONT}">'
                + (f'<div{field("title") if own else ""} style="font-size:17px;font-weight:700;color:{ink};margin:0 0 4px">'
                   f'{rich(block.get("title"))}</div>' if (block.get("title") or "").strip() else "")
                + f'<div{field("text") if own else ""} style="font-size:15px;line-height:1.5;color:{ink}">'
                  f'{rich(block.get("text"))}</div></td></tr></table>')
    if kind == "banner":
        bg = colour(block.get("color"), BANNER)
        accent = colour(block.get("accent"), BANNER_ACCENT)
        ink = ink_on(bg)
        eyebrow = (f'<table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:0 0 18px"><tr>'
                   f'<td{field("eyebrow")} style="background:{accent};border-radius:999px;padding:7px 14px;'
                   f'font-family:{FONT};font-size:12px;font-weight:800;letter-spacing:.1em;text-transform:uppercase;'
                   f'color:{ink_on(accent)}">{rich(block.get("eyebrow"))}</td></tr></table>'
                   if (block.get("eyebrow") or "").strip() else "")
        text = (f'<div{field("text")} style="margin:12px 0 0;font-family:{FONT};font-size:16px;line-height:1.55;'
                f'color:{mix(ink, bg, .25)}">{rich(block.get("text"))}</div>' if (block.get("text") or "").strip() else "")
        return (f'<table{mark(type="banner", color=block.get("color"), accent=block.get("accent"), font=block.get("font"))} role="presentation" '
                f'width="100%" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td style="background:{bg};border-radius:18px;padding:34px 32px 36px">{eyebrow}'
                f'<div{field("title")} style="margin:0;font-family:{font_of(block)};font-size:34px;line-height:1.15;'
                f'font-weight:700;color:{ink}">{rich(block.get("title"))}</div>{text}'
                f'<div style="margin:24px 0 0;height:4px;width:64px;border-radius:2px;background:{accent};font-size:0;'
                f'line-height:0">&nbsp;</div></td></tr></table>')
    if kind == "date":
        top = colour(block.get("color"), ACCENT)
        return (f'<table{mark(type="date", color=block.get("color"))} role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>'
                f'<td width="76" style="width:76px;vertical-align:middle">'
                f'<table role="presentation" width="76" cellpadding="0" cellspacing="0" border="0" '
                f'style="border:1px solid #E8E2D8;border-radius:14px;border-collapse:separate">'
                f'<tr><td{field("month")} align="center" style="background:{top};border-radius:13px 13px 0 0;padding:6px 0;'
                f'font-family:{FONT};font-size:12px;font-weight:800;letter-spacing:.12em;text-transform:uppercase;'
                f'color:{ink_on(top)}">{rich(block.get("month"))}</td></tr>'
                f'<tr><td{field("day")} align="center" style="padding:6px 0 8px;font-family:{SERIF};font-size:30px;'
                f'line-height:1.1;font-weight:700;color:{INK}">{rich(block.get("day"))}</td></tr></table></td>'
                f'<td style="padding-left:18px;vertical-align:middle;font-family:{FONT}">'
                f'<div{field("title")} style="font-size:18px;line-height:1.3;font-weight:700;color:{INK}">'
                f'{rich(block.get("title"))}</div>'
                f'<div{field("text")} style="margin-top:4px;font-size:15px;line-height:1.4;color:{MUTED}">'
                f'{rich(block.get("text"))}</div></td></tr></table>')
    if kind == "chips":
        bg = colour(block.get("color"), CHIP)
        lines = (block.get("items") or "").split("\n") if marks else fill(block.get("items")).split("\n")
        chips = "".join(
            f'<td style="padding:0 8px 8px 0"><div{" data-po-item" if marks else ""} style="background:{bg};'
            f'border:1px solid {mix(bg, INK, .1)};border-radius:999px;padding:9px 16px;font-family:{FONT};'
            f'font-size:15px;font-weight:700;white-space:nowrap;color:{ink_on(bg)}">'
            f'{rich(line.strip()) if marks else inline_html(line.strip(), track, link_style)}</div></td>'
            for line in lines if line.strip())
        label = (f'<div{field("label")} style="margin:0 0 10px;font-family:{FONT};font-size:12px;font-weight:700;'
                 f'letter-spacing:.12em;text-transform:uppercase;color:{MUTED}">{rich(block.get("label"))}</div>'
                 if (block.get("label") or "").strip() else "")
        if not chips and not marks:
            return ""
        return (f'<div{mark(type="chips", color=block.get("color"))}>{label}<table role="presentation" cellpadding="0" cellspacing="0" '
                f'border="0"><tr>{chips}</tr></table></div>')
    if kind == "divider":
        return '<div style="height:1px;line-height:1px;font-size:1px;background:#E4DFD6">&nbsp;</div>'
    if kind == "repeat":
        return _render_repeat(block, context, warnings=warnings, mode=mode, labels=labels)
    if kind == "html":
        if mode == "tags":
            from .convert import editor_html  # the editor canvas: made safe to show in the page, variables as tags
            return editor_html(block.get("html") or "", labels)
        try:
            out = render_jinja(block.get("html") or "", context, warnings)
        except TemplateNotAllowed as exc:
            warnings.append(str(exc))
            return ""
        if track:
            out = re.sub(r'href="(https?://[^"]+)"', lambda m: f'href="{html_lib.escape(track(html_lib.unescape(m.group(1))))}"', out)
        return out
    return ""


def shows(block, context):
    """False when the block has a "when" variable and that variable is empty (it is left out of the email)."""
    when = (block.get("when") or "").strip()
    if not when:
        return True
    value, found = lookup(context, when)
    return found and bool(value)


def cell(entry, item, *, mode="fill", warnings=None):
    """One cell of a repeat row: a field name ("total") or a little text with the item's fields ("{qty}× {name}")."""
    if not isinstance(item, dict):
        return "" if item is None else str(item)
    if "{" in entry:
        return fill_placeholders(entry, item, warnings, None, mode)
    value = item.get(entry, "")
    return "" if value is None else str(value)


def _render_repeat(block, context, *, warnings, mode, labels):
    source = block.get("source") or ""
    show = block.get("show") or []
    if mode == "tags":
        label = (labels or {}).get(source) or source
        fields = [m.group(1) for f in show for m in PLACEHOLDER_RE.finditer(f)] + [f for f in show if "{" not in f]
        items = [{f: f"\x00{f.replace('_', ' ')}\x01" for f in fields} if show else f"\x00{label}\x01"]
        note = f'<div style="font-family:{FONT};font-size:12px;color:{MUTED};padding-bottom:6px">One row for each of: {html_lib.escape(label)}</div>'
    else:
        items, found = lookup(context, source)
        if not found or not isinstance(items, list):
            warnings.append(f"Unknown list {source}")
            items = []
        note = ""
    rows = []
    for item in items:
        cells = []
        columns = show if isinstance(item, dict) else ["."]
        for i, name in enumerate(columns):
            value = cell(name, item, mode="tags" if mode == "tags" else "fill")
            align = "right" if i == len(columns) - 1 and len(columns) > 1 else "left"
            weight = "600" if i == 0 else "400"
            cells.append(f'<td style="padding:10px 0;border-bottom:1px solid #F0ECE5;font-family:{FONT};font-size:15px;'
                         f'color:{INK};text-align:{align};font-weight:{weight}">{inline_html(value)}</td>')
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return note + ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                   + "".join(rows) + "</table>")


def render_blocks(blocks, context, *, warnings=None, labels=None, mode="fill", track=None, wrap_ids=False):
    """Blocks as table rows. wrap_ids adds data-block-id for the editor canvas."""
    warnings = warnings if warnings is not None else []
    rows = []
    for block in blocks or []:
        if mode == "fill" and not wrap_ids and not shows(block, context):
            continue
        inner = render_block(block, context, warnings=warnings, labels=labels, mode=mode, track=track)
        if wrap_ids and block.get("type") == "html" and mode == "fill":
            from .convert import editor_html  # the editor's sample view sits in the page: no scripts
            inner = editor_html(inner, labels)
        if wrap_ids and (block.get("when") or "").strip():
            when = block["when"].strip()
            label = (labels or {}).get(when) or when
            inner = (f'<div style="font-family:{FONT};font-size:12px;color:{MUTED};padding-bottom:6px">'
                     f'Only when there is: {html_lib.escape(str(label))}</div>' + inner)
        if not inner and not wrap_ids:
            continue
        attr = f' data-block-id="{html_lib.escape(str(block.get("id", "")))}"' if wrap_ids else ""
        rows.append(f'<tr><td{attr} style="padding:10px 32px">{inner}</td></tr>')
    return "".join(rows)


def blocks_to_text(blocks, context, warnings=None):
    """The plain-text part of an email."""
    out = []
    for block in blocks or []:
        if not shows(block, context):
            continue
        kind = block.get("type")
        fill = lambda v: strip_marks(fill_placeholders(v or "", context, warnings))  # noqa: E731
        if kind == "heading":
            eyebrow = fill(block.get("eyebrow")).strip()
            out.append((eyebrow + "\n" if eyebrow else "") + fill(block.get("text")).upper())
        elif kind == "text":
            out.append(fill(block.get("text")))
        elif kind == "image" and block.get("alt"):
            out.append(f"[{block['alt']}]")
        elif kind == "button":
            out.append(f"{fill(block.get('text'))}: {fill(block.get('href'))}")
        elif kind == "card":
            out.append(f"{fill(block.get('title'))}\n{fill(block.get('text'))}")
        elif kind == "banner":
            out.append("\n".join(p for p in (fill(block.get("eyebrow")), fill(block.get("title")).upper(),
                                             fill(block.get("text"))) if p.strip()))
        elif kind == "date":
            out.append(f"{fill(block.get('title'))}\n{fill(block.get('text'))}")
        elif kind == "chips":
            items = [line.strip() for line in fill(block.get("items")).split("\n") if line.strip()]
            if items:
                label = fill(block.get("label")).strip()
                out.append((label + "\n" if label else "") + ", ".join(items))
        elif kind == "divider":
            out.append("-" * 30)
        elif kind == "repeat":
            items, found = lookup(context, block.get("source") or "")
            for item in items if found and isinstance(items, list) else []:
                columns = block.get("show") or [] if isinstance(item, dict) else ["."]
                out.append("  ".join(strip_marks(cell(f, item)) for f in columns))
        elif kind == "html":
            try:
                body = render_jinja(block.get("html") or "", context)
            except TemplateNotAllowed:
                body = ""
            out.append(html_to_text(body))
    return "\n\n".join(p for p in out if p.strip())


# --------------------------------------------------------------------------- HTML mode (sandboxed Jinja)

class _Quiet(Undefined):
    """An unknown variable renders as empty and is noted as a warning."""

    __slots__ = ()

    def _note(self):
        _missing.append(self._undefined_name or "?")

    def __str__(self):
        self._note()
        return ""

    def __iter__(self):
        self._note()
        return iter(())

    def __getattr__(self, name):
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    __getitem__ = __getattr__


_missing = []
_ALLOWED_NODES = (nodes.Template, nodes.Output, nodes.TemplateData, nodes.Name, nodes.Getattr, nodes.Getitem,
                  nodes.Const, nodes.For, nodes.If, nodes.Not, nodes.And, nodes.Or)


class TemplateNotAllowed(ValueError):
    pass


class _Env(SandboxedEnvironment):
    """Dotted names read dictionary keys first, so {{ order.items }} is the data, not dict.items."""

    def getattr(self, obj, attribute):
        if isinstance(obj, dict):
            return obj[attribute] if attribute in obj else self.undefined(obj=obj, name=attribute)
        return super().getattr(obj, attribute)


def _jinja_env():
    return _Env(autoescape=True, undefined=_Quiet)


def validate_jinja(source):
    """Only variable output, for loops and if/else on a variable are allowed. Raises TemplateNotAllowed."""
    env = _jinja_env()
    try:
        tree = env.parse(source or "")
    except Exception as exc:  # jinja2.TemplateSyntaxError
        raise TemplateNotAllowed(f"The template has a mistake: {exc}") from exc
    for node in tree.find_all(nodes.Node):
        if not isinstance(node, _ALLOWED_NODES):
            raise TemplateNotAllowed(
                f"Only {{{{ variables }}}}, {{% for %}} loops and {{% if %}} can be used here (found {type(node).__name__.lower()})."
            )
        if isinstance(node, nodes.For) and (node.else_ or node.test or node.recursive):
            raise TemplateNotAllowed("Loops cannot use else, if or recursive here.")
        if isinstance(node, nodes.Getattr) and node.attr.startswith("_"):
            raise TemplateNotAllowed("Names that start with an underscore cannot be used.")
    return True


def render_jinja(source, context, warnings=None):
    validate_jinja(source)
    del _missing[:]
    safe_context = {k: v for k, v in context.items() if not k.startswith("_")}
    out = _jinja_env().from_string(source or "").render(**safe_context)
    if warnings is not None:
        warnings.extend(f"Unknown variable {name}" for name in dict.fromkeys(_missing))
    del _missing[:]
    return out


def placeholders_to_jinja(text):
    """{order.number} -> {{ order.number }}; campaign shorthands map to person.*"""
    def repl(m):
        name = m.group(1)
        if name in ("first_name", "last_name"):
            name = f"person.{name}"
        return "{{ " + name + " }}"

    return PLACEHOLDER_RE.sub(repl, text or "")


def html_to_text(body):
    """The plain-text part of some email HTML."""
    text = re.sub(r"</(p|div|tr|h\d|li)>|<br\s*/?>", "\n", body or "")
    return re.sub(r"\n{3,}", "\n\n", html_lib.unescape(re.sub(r"<[^>]+>", "", text))).strip()


_HREF_MARK = "https://link.post-office.invalid/"


def _editable_block(block):
    """One block as HTML with Jinja placeholders, the way HTML mode shows it (content/convert.py reads it back)."""
    kind = block.get("type")
    if kind == "html":
        return block.get("html") or ""
    if kind == "repeat":
        source = block.get("source") or ""
        show = block.get("show") or []
        loop_var = "item"
        cells = []
        for i, entry in enumerate(show or ["."]):
            if entry == ".":
                value = "{{ " + loop_var + " }}"
            elif "{" in entry:
                value = html_lib.escape(entry, quote=False)
                value = PLACEHOLDER_RE.sub(lambda m: "{{ " + loop_var + "." + m.group(1) + " }}", value)
            else:
                value = "{{ " + loop_var + "." + entry + " }}"
            align = "right" if i == len(show) - 1 and len(show) > 1 else "left"
            weight = "600" if i == 0 else "400"
            cells.append(f'<td style="padding:10px 0;border-bottom:1px solid #F0ECE5;font-family:{FONT};font-size:15px;'
                         f'color:{INK};text-align:{align};font-weight:{weight}">{value}</td>')
        return ('<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">'
                "{% for " + loop_var + " in " + source + " %}<tr>" + "".join(cells) + "</tr>{% endfor %}</table>")
    # A link may be a placeholder ({link}), which render_block would refuse as an unsafe address: it goes through as
    # a numbered stand-in and comes back as {{ link }}.
    hrefs = []

    def stand_in(href):
        hrefs.append(href)
        return f"{_HREF_MARK}{len(hrefs) - 1}"

    block = dict(block)
    if kind in ("button", "image") and block.get("href"):
        block["href"] = stand_in(block["href"])
    for name in ("text", "title"):
        if block.get(name):
            block[name] = _LINK_RE.sub(lambda m: f"[{m.group(1)}]({stand_in(m.group(2))})", block[name])
    inner = render_block(block, {}, warnings=[], labels=_IdentityLabels(), mode="tags")
    for n in range(len(hrefs) - 1, -1, -1):
        inner = inner.replace(f"{_HREF_MARK}{n}", html_lib.escape(placeholders_to_jinja(hrefs[n])))
    inner = _TAG_RE.sub(lambda m: m.group(1), inner)
    return re.sub(r'<span class="po-var"[^>]*>(.*?)</span>', lambda m: placeholders_to_jinja("{" + m.group(1) + "}"), inner)


def blocks_to_editable_html(blocks):
    """What HTML mode starts from: every block's HTML with Jinja placeholders, one row each, so switching back to the
    visual editor (content/convert.py) gives the same blocks."""
    rows = []
    for block in blocks or []:
        inner = _editable_block(block)
        when = (block.get("when") or "").strip()
        if when:
            inner = "{% if " + when + " %}" + inner + "{% endif %}"
        rows.append(f'<tr><td style="padding:10px 32px">{inner}</td></tr>')
    return "\n".join(rows)


class _IdentityLabels(dict):
    """labels mapping that returns the variable name itself."""

    def get(self, key, default=None):
        return key

    def __bool__(self):
        # An empty dict is falsy, and fill_placeholders would then ignore these labels.
        return True


# --------------------------------------------------------------------------- the whole email

def _footer_html(org, message_type, links, lang, reason=None, list_name=None):
    with translation.override(lang if lang in settings.SHIPPED_TRANSLATIONS else "en"):
        if reason is None:
            if message_type == "newsletter":
                reason = (_("You are getting this because you signed up for %(list)s.") % {"list": list_name}
                          if list_name else _("You are getting this because you signed up for news from us."))
            else:
                reason = _("You are getting this because of something you did with us, such as an order or a shift.")
        parts = [f'<div style="font-weight:600;color:{INK}">{html_lib.escape(org.name)}</div>']
        if org.mailing_address:
            parts.append(f"<div>{html_lib.escape(org.mailing_address)}</div>")
        parts.append(f'<div style="margin-top:8px">{html_lib.escape(reason)}</div>')
        # Plain calls (not inside f-strings) so makemessages can find them.
        word_unsub, word_prefs, word_tg = _("Unsubscribe"), _("Manage preferences"), _("Get this on Telegram")
        link_bits = []
        style = f'style="color:{ACCENT};font-weight:600"'
        if message_type == "newsletter":
            link_bits.append(f'<a href="{html_lib.escape(links.get("unsubscribe") or "#")}" {style}>{word_unsub}</a>')
        if links.get("preferences"):
            link_bits.append(f'<a href="{html_lib.escape(links["preferences"])}" {style}>{word_prefs}</a>')
        if links.get("telegram"):
            link_bits.append(f'<a href="{html_lib.escape(links["telegram"])}" {style}>{word_tg}</a>')
        if link_bits:
            parts.append(f'<div style="margin-top:8px">{" &nbsp;·&nbsp; ".join(link_bits)}</div>')
    return (f'<tr><td data-footer style="padding:22px 32px 28px;border-top:1px solid #F0ECE5;font-family:{FONT};'
            f'font-size:13px;line-height:1.5;color:{MUTED}">{"".join(parts)}</td></tr>')


def _footer_text(org, message_type, links, lang):
    with translation.override(lang if lang in settings.SHIPPED_TRANSLATIONS else "en"):
        word_unsub, word_prefs = _("Unsubscribe"), _("Manage preferences")
        lines = [org.name]
        if org.mailing_address:
            lines.append(org.mailing_address)
        if message_type == "newsletter" and links.get("unsubscribe"):
            lines.append(f'{word_unsub}: {links["unsubscribe"]}')
        if links.get("preferences"):
            lines.append(f'{word_prefs}: {links["preferences"]}')
    return "\n".join(lines)


def wrap_email(body_rows, *, org, lang, preview_text="", footer_row="", pixel_url="", header=True):
    """The 600 px centred table every email shares."""
    pre = (f'<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:transparent">'
           f'{html_lib.escape(preview_text)}</div>') if preview_text else ""
    head = (f'<tr><td data-header style="padding:26px 32px 8px;font-family:{FONT};font-size:15px;font-weight:700;'
            f'letter-spacing:.02em;color:{ACCENT}">{html_lib.escape(org.name)}</td></tr>') if header else ""
    pixel = f'<img src="{html_lib.escape(pixel_url)}" width="1" height="1" alt="" style="display:block;border:0">' if pixel_url else ""
    return (
        f'<!doctype html><html lang="{html_lib.escape(lang)}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1"></head>'
        f'<body style="margin:0;padding:0;background:#F3F0EB">{pre}'
        f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background:#F3F0EB">'
        f'<tr><td align="center" style="padding:24px 12px">'
        f'<table role="presentation" width="{EMAIL_WIDTH}" cellpadding="0" cellspacing="0" border="0" '
        f'style="width:100%;max-width:{EMAIL_WIDTH}px;background:#FFFFFF;border-radius:20px">'
        f'{head}{body_rows}<tr><td style="height:14px;line-height:14px;font-size:14px">&nbsp;</td></tr>{footer_row}'
        f'</table>{pixel}</td></tr></table></body></html>'
    )


def render_email(content, context, *, message_type="newsletter", org=None, labels=None, mode="fill",
                 track=None, pixel_url="", list_name=None, wrap_ids=False):
    """Render an email Content.

    context       from build_context() or sample_context()
    message_type  "newsletter" (unsubscribe footer) or "service" (reason line only)
    labels        {variable: label} for mode "tags" (the editor canvas)
    mode          "fill" for real sends and sample previews, "tags" to show orange tags
    track         optional function(url) -> tracked url, for newsletter links
    pixel_url     optional open-tracking pixel
    wrap_ids      add data-block-id to each block's cell (editor canvas)
    """
    org = org or Organization.get()
    lang = content.language
    warnings = []
    links = context.get("_links") or {}
    subject = fill_placeholders(content.subject, context, warnings, labels, "fill" if mode == "fill" else "tags")
    subject = _TAG_RE.sub(lambda m: "{" + m.group(1) + "}", subject)
    preview = _TAG_RE.sub(lambda m: m.group(1), fill_placeholders(content.preview_text, context, None, labels, mode))
    footer = _footer_html(org, message_type, links, lang, list_name=list_name)
    if content.mode == "html":
        try:
            body = render_jinja(content.html, context, warnings)
        except TemplateNotAllowed as exc:
            warnings.append(str(exc))
            body = ""
        if track:
            body = re.sub(r'href="(https?://[^"]+)"', lambda m: f'href="{html_lib.escape(track(html_lib.unescape(m.group(1))))}"', body)
        stripped = body.lstrip().lower()
        if stripped.startswith("<tr"):
            rows = body
        else:
            rows = f'<tr><td style="padding:10px 32px;font-family:{FONT};font-size:16px;line-height:1.55;color:{INK}">{body}</td></tr>'
        text = html_to_text(body)
    else:
        rows = render_blocks(content.blocks, context, warnings=warnings, labels=labels, mode=mode, track=track, wrap_ids=wrap_ids)
        text = blocks_to_text(content.blocks, context)
        if wrap_ids:
            # The editor canvas sorts the rows of this body; real sends never set wrap_ids.
            rows = f"<tbody data-blocks>{rows}</tbody>"
    html = wrap_email(rows, org=org, lang=lang, preview_text=preview, footer_row=footer, pixel_url=pixel_url)
    text = (text + "\n\n--\n" + _footer_text(org, message_type, links, lang)).strip()
    return RenderedEmail(subject=subject.strip(), html=html, text=text, preview_text=preview, warnings=warnings)


# --------------------------------------------------------------------------- notifications

TELEGRAM_LIMIT = 4096
TELEGRAM_CAPTION_LIMIT = 1024
PUSH_LIMIT = 150


def telegram_html(text):
    """*bold*, _italic_, [label](url) as Telegram HTML."""
    out = inline_html(text, tag_html=lambda label: html_lib.escape(label))
    return out.replace("<strong>", "<b>").replace("</strong>", "</b>").replace("<em>", "<i>").replace("</em>", "</i>")


def push_text(text):
    plain = _LINK_RE.sub(lambda m: m.group(1), text or "")
    plain = _BOLD_RE.sub(r"\1", plain)
    plain = _ITALIC_RE.sub(r"\1", plain)
    plain = re.sub(r"\s+", " ", plain).strip()
    return plain if len(plain) <= PUSH_LIMIT else plain[:PUSH_LIMIT - 1].rstrip() + "…"


def render_notification(content, context, *, track=None):
    """Render a notification Content for Telegram and push."""
    warnings = []
    text = fill_placeholders(content.text, context, warnings)
    button_url = safe_url(fill_placeholders(content.button_url, context, warnings))
    image_url = ""
    if content.image:
        try:
            image_url = content.image.url
            if image_url.startswith("/"):
                image_url = settings.PUBLIC_URL + image_url
        except ValueError:
            image_url = ""
    return RenderedNotification(
        text=text,
        telegram_html=telegram_html(text),
        push_body=push_text(text),
        button_label=fill_placeholders(content.button_label, context, warnings),
        button_url=track(button_url) if (track and button_url) else button_url,
        image_url=image_url,
        warnings=warnings,
    )
