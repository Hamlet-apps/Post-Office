"""HTML -> visual blocks, so an email can move between the HTML editor and the visual one without losing anything.

html_to_blocks() reads email HTML (what HTML mode shows, what a building registers, or what staff typed) and turns
what it recognises into the editor's own blocks:

    <h1>..<h6>                      heading (its text-align kept)
    <p>, loose text, <ul>/<ol>      text (*bold*, _italic_, [label](url), {placeholders}; list items become lines)
    a link styled as a button       button
    <img>, a linked <img>           image
    <hr>, a 1px high coloured div   divider
    a coloured box (div, 1-cell table)  card (a bold first line becomes its title)
    {% for x in list %} rows / <li> repeat (each cell a field, "{qty}× {name}" text, or the item itself)
    {% if name %} ... {% endif %}   the blocks inside, shown only when that variable has a value ("when")

Anything else (a two-column layout, {% if %} with else, styling the editor has no control for) becomes an "html"
block holding exactly that piece of HTML, so nothing is ever lost; staff edit it as code in the visual editor. If
the HTML can't be read at all, the whole of it becomes one html block.

editor_html() is how the visual editor's canvas shows an html block: scripts and event handlers removed (the canvas
is part of the page), {{ variables }} as orange tags and {% statements %} as grey ones.
"""
import html as html_lib
import re
from html.parser import HTMLParser

from .render import INK, TemplateNotAllowed, validate_jinja

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
INLINE = {"a", "abbr", "b", "big", "br", "cite", "code", "em", "font", "i", "kbd", "mark", "q", "s", "small", "span",
          "strike", "strong", "sub", "sup", "time", "u", "wbr"}
CONTAINERS = {"article", "body", "center", "div", "footer", "header", "html", "main", "section", "tbody", "thead"}
STATEMENT_RE = re.compile(r"(\{%-?\s*(.*?)\s*-?%\})", re.S)
EXPRESSION_RE = re.compile(r"\{\{-?\s*(.*?)\s*-?\}\}", re.S)
PATH_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)*$")
FOR_RE = re.compile(r"^for\s+([A-Za-z_][A-Za-z0-9_]*)\s+in\s+([A-Za-z_][A-Za-z0-9_.]*)$")
IF_RE = re.compile(r"^if\s+([A-Za-z_][A-Za-z0-9_.]*)$")
UNSAFE = {"script", "style", "iframe", "object", "embed", "form", "input", "button", "textarea", "select", "link",
          "meta", "base", "frame", "frameset", "applet", "svg", "math", "head", "title"}


class CannotConvert(Exception):
    """This piece has no visual block; it is kept as an html block instead."""


# --------------------------------------------------------------------------- a small tree

class Element:
    __slots__ = ("tag", "attrs", "children")

    def __init__(self, tag, attrs):
        self.tag, self.attrs, self.children = tag, attrs, []

    def style(self):
        return (self.attrs.get("style") or "").lower().replace(" ", "")

    def elements(self):
        return [c for c in self.children if isinstance(c, Element)]


class Raw:
    """A comment or doctype: kept as written."""
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text


class _Builder(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = Element("#root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        element = Element(tag, {k: (v if v is not None else "") for k, v in attrs})
        self.stack[-1].children.append(element)
        if tag not in VOID:
            self.stack.append(element)

    def handle_startendtag(self, tag, attrs):
        self.stack[-1].children.append(Element(tag, {k: (v if v is not None else "") for k, v in attrs}))

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        children = self.stack[-1].children
        if children and isinstance(children[-1], str):
            children[-1] += data
        else:
            children.append(data)

    def handle_comment(self, data):
        self.stack[-1].children.append(Raw(f"<!--{data}-->"))

    def handle_decl(self, decl):
        self.stack[-1].children.append(Raw(f"<!{decl}>"))


def parse(source):
    builder = _Builder()
    builder.feed(source or "")
    builder.close()
    return builder.root


def serialize(node):
    if isinstance(node, str):
        return html_lib.escape(node, quote=False)
    if isinstance(node, Raw):
        return node.text
    if node.tag == "#root":
        return "".join(serialize(c) for c in node.children)
    attrs = "".join(f' {k}="{html_lib.escape(v)}"' if v != "" else f" {k}" for k, v in node.attrs.items())
    if node.tag in VOID:
        return f"<{node.tag}{attrs}>"
    return f"<{node.tag}{attrs}>{''.join(serialize(c) for c in node.children)}</{node.tag}>"


# --------------------------------------------------------------------------- flow: nodes and {% statements %}

def tokens(children):
    """Children with {% statements %} in their text split out as ("stmt", "if x") pairs."""
    out = []
    for child in children:
        if not isinstance(child, str):
            out.append(child)
            continue
        pos = 0
        for m in STATEMENT_RE.finditer(child):
            if m.start() > pos:
                out.append(child[pos:m.start()])
            out.append(("stmt", m.group(2).strip()))
            pos = m.end()
        if pos < len(child):
            out.append(child[pos:])
    return out


def _word(token):
    return token[1].split()[0] if token[1].split() else ""


def _matching(items, start, opener, closer):
    """Index of the statement that closes items[start] (an opener), counting nesting."""
    depth = 0
    for i in range(start, len(items)):
        item = items[i]
        if isinstance(item, tuple):
            word = _word(item)
            if word == opener:
                depth += 1
            elif word == closer:
                depth -= 1
                if depth == 0:
                    return i
    raise CannotConvert("unbalanced")


def _source(items):
    out = []
    for item in items:
        out.append("{% " + item[1] + " %}" if isinstance(item, tuple) else serialize(item))
    return "".join(out)


def _blank(item):
    return isinstance(item, str) and not item.strip()


# --------------------------------------------------------------------------- inline text

def _placeholder(expr, loop_var=None):
    expr = expr.strip()
    if not PATH_RE.match(expr):
        raise CannotConvert("expression")
    if expr in ("person.first_name", "person.last_name"):
        expr = expr.split(".", 1)[1]
    return "{" + expr + "}"


def _text_piece(text):
    text = re.sub(r"\s+", " ", text)
    return EXPRESSION_RE.sub(lambda m: _placeholder(m.group(1)), text)


def inline(items):
    """Inline HTML as the editor's text: *bold*, _italic_, [label](url), line breaks, {placeholders}."""
    out = []
    for item in items:
        if isinstance(item, tuple) or isinstance(item, Raw):
            raise CannotConvert("statement inside text")
        if isinstance(item, str):
            out.append(_text_piece(item))
            continue
        tag = item.tag
        if tag == "br":
            out.append("\n")
        elif tag in ("strong", "b"):
            out.append(_mark(inline(tokens(item.children)), "*"))
        elif tag in ("em", "i"):
            out.append(_mark(inline(tokens(item.children)), "_"))
        elif tag == "a":
            label = inline(tokens(item.children)).strip()
            href = _href(item.attrs.get("href") or "")
            out.append(f"[{label}]({href})" if href and label else label)
        elif tag in INLINE:
            out.append(inline(tokens(item.children)))
        else:
            raise CannotConvert(f"<{tag}> inside text")
    text = "".join(out)
    text = re.sub(r" *\n *", "\n", text)
    return text.strip(" ")


def _mark(text, mark):
    core = text.strip()
    if not core:
        return text
    lead = " " if text[:1] == " " else ""
    trail = " " if text[-1:] == " " else ""
    return f"{lead}{mark}{core}{mark}{trail}"


def _href(href):
    href = href.strip()
    if re.search(r"\s", EXPRESSION_RE.sub("", href)):
        raise CannotConvert("link with spaces")
    return EXPRESSION_RE.sub(lambda m: _placeholder(m.group(1)), href)


def _is_button_link(element):
    style = element.style()
    return element.tag == "a" and bool(element.attrs.get("href")) and (
        "background" in style or ("inline-block" in style and "padding" in style))


def _button(link, box=None):
    text = inline(tokens(link.children)).strip()
    if not text or "\n" in text:
        raise CannotConvert("button text")
    block = {"type": "button", "text": text, "href": _href(link.attrs.get("href") or "")}
    colour = _colour(link, background=True) or (_colour(box, background=True) if box is not None else "")
    if colour:
        block["color"] = colour
    return block


def _lone(element):
    """The only meaningful child element of element (ignoring whitespace), or None."""
    kids = [c for c in element.children if not _blank(c)]
    return kids[0] if len(kids) == 1 and isinstance(kids[0], Element) else None


# --------------------------------------------------------------------------- blocks

def _align(element):
    m = re.search(r"text-align:(left|center|right)", element.style())
    if m:
        return m.group(1)
    return element.attrs.get("align") if element.attrs.get("align") in ("left", "center", "right") else "left"


def _hex(value):
    value = value.upper()
    return "#" + "".join(c * 2 for c in value[1:]) if len(value) == 4 else value


def _colour(element, background=False):
    """The element's own text (or background) colour, as #RRGGBB, else ""."""
    style = element.style()
    pattern = r"background(?:-color)?:(#[0-9a-f]{6}|#[0-9a-f]{3})\b" if background else \
        r"(?:^|;)color:(#[0-9a-f]{6}|#[0-9a-f]{3})\b"
    m = re.search(pattern, style)
    if m:
        value = _hex(m.group(1))
        return "" if not background and value == INK else value  # Post Office's own ink is no choice
    bg = element.attrs.get("bgcolor") or ""
    return _hex(bg) if background and re.fullmatch(r"#[0-9A-Fa-f]{6}|#[0-9A-Fa-f]{3}", bg) else ""


def _small(element):
    m = re.search(r"font-size:(\d+)px", element.style())
    return bool(m) and int(m.group(1)) <= 14


def _bold(element):
    m = re.search(r"font-weight:(\d+|bold)", element.style())
    return bool(m) and (m.group(1) == "bold" or int(m.group(1)) >= 600)


def _text_block(items, element=None):
    """A text block; with the element it came from, its colour, small size and bold (all of it) are kept, and a
    small capitals line becomes a label (_eyebrow) that html_to_blocks puts on the heading after it."""
    text = inline(items).strip()
    if not text:
        return []
    block = {"type": "text", "text": text}
    if element is not None:
        colour = _colour(element)
        if "text-transform:uppercase" in element.style() and "\n" not in text:
            block["_eyebrow"] = colour
            return [block]
        if colour:
            block["color"] = colour
        if _small(element):
            block["size"] = "small"
        if _bold(element) and "\n" not in text and "*" not in text:
            block["text"] = f"*{text}*"
    return [block]


def _has_box(element):
    style = element.style()
    return ("background" in style and "background:none" not in style and "background:transparent" not in style) \
        or element.attrs.get("bgcolor")


PARTS = ("div", "p", "strong", "b", "h2", "h3", "h4")


def _card(box):
    """A coloured box: two parts are a title and text, one part (or just text) is text."""
    colour = _colour(box, background=True)
    return [dict(b, color=colour) if colour else b for b in _card_parts(box)]


def _card_parts(box):
    parts = [c for c in box.children if not _blank(c)]
    if len(parts) == 2 and all(isinstance(p, Element) and p.tag in PARTS and not _has_blocks(p) for p in parts):
        first, second = parts
        return [{"type": "card", "title": inline(tokens(first.children)).strip(),
                 "text": inline(tokens(second.children)).strip()}]
    if len(parts) == 1 and isinstance(parts[0], Element) and parts[0].tag in ("div", "p") and not _has_blocks(parts[0]):
        return [{"type": "card", "title": "", "text": inline(tokens(parts[0].children)).strip()}]
    if _has_blocks(box):
        raise CannotConvert("box with blocks inside")
    return [{"type": "card", "title": "", "text": inline(tokens(box.children)).strip()}]


def _has_blocks(element):
    return any(c.tag not in INLINE for c in element.elements())


def _single_cell(table):
    """The one <td> of a table with one row and one cell, else None."""
    rows = [r for r in _rows(table)]
    if len(rows) != 1:
        return None
    cells = [c for c in rows[0].elements() if c.tag in ("td", "th")]
    return cells[0] if len(cells) == 1 and len(rows[0].elements()) == 1 else None


def _rows(table):
    for child in table.elements():
        if child.tag in ("tbody", "thead", "tfoot"):
            yield from _rows(child)
        elif child.tag == "tr":
            yield child


def _repeat_from(loop_var, source, cell_items):
    """A repeat block for {% for loop_var in source %} with these cells (each a list of items)."""
    show = []
    for items in cell_items:
        text = inline(items).strip()
        if text == "{" + loop_var + "}":
            if len(cell_items) != 1:
                raise CannotConvert("item and fields")
            return {"type": "repeat", "source": source, "show": []}
        names = re.findall(r"\{([A-Za-z_][A-Za-z0-9_.]*)\}", text)
        if any(not n.startswith(loop_var + ".") for n in names):
            raise CannotConvert("cell uses something other than the item")
        whole = re.fullmatch(r"\{" + re.escape(loop_var) + r"\.([A-Za-z_][A-Za-z0-9_]*)\}", text)
        show.append(whole.group(1) if whole else text.replace("{" + loop_var + ".", "{"))
    if not show:
        raise CannotConvert("empty row")
    return {"type": "repeat", "source": source, "show": show}


def _loops(items):
    """[(loop_var, source, [elements])] when items are only {% for %} loops around elements, else None."""
    items = [i for i in items if not _blank(i)]
    loops, i = [], 0
    while i < len(items):
        item = items[i]
        if not (isinstance(item, tuple) and _word(item) == "for"):
            return None
        m = FOR_RE.match(item[1])
        if not m:
            return None
        end = _matching(items, i, "for", "endfor")
        inside = items[i + 1:end]
        if any(not isinstance(x, Element) for x in inside):
            return None
        loops.append((m.group(1), m.group(2), inside))
        i = end + 1
    return loops or None


def _table(table):
    # A table of {% for %} rows: one repeat block per loop.
    body = table
    kids = [c for c in table.children if not _blank(c)]
    if len(kids) == 1 and isinstance(kids[0], Element) and kids[0].tag == "tbody":
        body = kids[0]
    loops = _loops(tokens(body.children))
    if loops:
        out = []
        for loop_var, source, rows in loops:
            if len(rows) != 1 or rows[0].tag != "tr":
                raise CannotConvert("loop of several rows")
            cells = [c for c in rows[0].elements() if c.tag in ("td", "th")]
            out.append(_repeat_from(loop_var, source, [tokens(c.children) for c in cells]))
        return out
    details = _details(table, body)
    if details is not None:
        return details
    if any(isinstance(t, tuple) for t in tokens(body.children)):
        raise CannotConvert("statements between rows")
    links = _find(table, "a")
    if len(links) == 1 and not _find(table, "img") and _is_button_link_or_boxed(links[0], table):
        boxed = next((td for td in _find(table, "td") if _has_box(td)), None)
        return [_button(links[0], boxed)]
    one = _single_cell(table)
    if one is not None:
        if _has_box(one):
            return _card(one)
        return convert_flow(tokens(one.children), strict=True)
    rows = list(_rows(table))
    if rows and all(len([c for c in r.elements() if c.tag in ("td", "th")]) == 1 and len(r.elements()) == 1 for r in rows):
        out = []
        for row in rows:
            out.extend(_row(row.elements()[0]))
        return out
    raise CannotConvert("table layout")


def _details(table, body):
    """A coloured table of label rows (small capitals) each followed by its value, some maybe inside
    {% if name %}: a box per label. None when the table isn't that."""
    if not _has_box(table):
        return None
    colour = _colour(table, background=True)
    out, label, when = [], None, ""
    for item in tokens(body.children):
        if _blank(item):
            continue
        if isinstance(item, tuple):
            word = _word(item)
            head = IF_RE.match(item[1])
            if word == "if" and head and not when and label is None:
                when = head.group(1)
            elif word == "endif" and when and label is None:
                when = ""
            else:
                return None
            continue
        if not (isinstance(item, Element) and item.tag == "tr"):
            return None
        cells = item.elements()
        if len(cells) != 1 or cells[0].tag not in ("td", "th") or _has_blocks(cells[0]):
            return None
        cell = cells[0]
        if label is None:
            if "text-transform:uppercase" not in cell.style():
                return None
            label = inline(tokens(cell.children)).strip()
            continue
        block = {"type": "card", "title": label, "text": inline(tokens(cell.children)).strip()}
        if colour:
            block["color"] = colour
        if when:
            block["when"] = when
        out.append(block)
        label = None
    return out if out and label is None and not when else None


def _is_button_link_or_boxed(link, table):
    if _is_button_link(link):
        return True
    text = re.sub(r"\s+", "", "".join(_texts(table)))
    return text == re.sub(r"\s+", "", "".join(_texts(link))) and bool(link.attrs.get("href")) and \
        any(_has_box(td) for td in _find(table, "td"))


def _find(element, tag):
    found = []
    for child in element.elements():
        if child.tag == tag:
            found.append(child)
        found.extend(_find(child, tag))
    return found


def _texts(element):
    for child in element.children:
        if isinstance(child, str):
            yield child
        elif isinstance(child, Element):
            yield from _texts(child)


def _row(cell):
    """One layout row (what HTML mode shows for one block): its blocks, paragraphs kept together in one text block."""
    blocks = convert_flow(tokens(cell.children))
    if len(blocks) > 1 and all(b["type"] == "text" and set(b) <= {"type", "text", "when"} for b in blocks) \
            and len({b.get("when", "") for b in blocks}) == 1:
        merged = {"type": "text", "text": "\n\n".join(b["text"] for b in blocks)}
        if blocks[0].get("when"):
            merged["when"] = blocks[0]["when"]
        return [merged]
    return blocks


def _list(element):
    items = tokens(element.children)
    loops = _loops(items)
    if loops:
        out = []
        for loop_var, source, lis in loops:
            if len(lis) != 1 or lis[0].tag != "li":
                raise CannotConvert("loop of several items")
            out.append(_repeat_from(loop_var, source, [tokens(lis[0].children)]))
        return out
    lines = []
    for n, item in enumerate(i for i in items if not _blank(i)):
        if not (isinstance(item, Element) and item.tag == "li"):
            raise CannotConvert("list content")
        lead = f"{n + 1}. " if element.tag == "ol" else "• "
        lines.append(lead + inline(tokens(item.children)).strip())
    return [{"type": "text", "text": "\n".join(lines)}] if lines else []


MARKED = {"heading": ("align", "font", "color", "accent"), "text": ("color", "size"), "button": ("color",), "card": ("color",),
          "banner": ("color", "accent", "font"), "date": ("color",), "chips": ("color",)}


TEXT_FIELDS = {"heading": ("text", "eyebrow"), "text": ("text",), "button": ("text",), "card": ("title", "text"),
               "banner": ("eyebrow", "title", "text"), "date": ("month", "day", "title", "text"), "chips": ("label",)}


def _walk(element):
    yield element
    for child in element.elements():
        yield from _walk(child)


def _marked(element):
    """A block HTML mode wrote with data-po marks (content/render.py): its settings and the fields it marked."""
    kind = element.attrs.get("data-po")
    if kind not in MARKED:
        raise CannotConvert("unknown block")
    block, items = {"type": kind}, []
    for name in MARKED[kind]:
        if element.attrs.get(f"data-po-{name}"):
            block[name] = element.attrs[f"data-po-{name}"]
    for el in _walk(element):
        name = el.attrs.get("data-po-field")
        if name:
            block[name] = inline(tokens(el.children)).strip()
        if "data-po-href" in el.attrs:
            block["href"] = _href(el.attrs.get("href") or "")
        if "data-po-item" in el.attrs:
            items.append(inline(tokens(el.children)).strip())
    if kind == "chips":
        block["items"] = "\n".join(i for i in items if i)
    for name in TEXT_FIELDS[kind]:  # an empty one isn't drawn, so it has no element
        block.setdefault(name, "")
    return [block]


def _element(element):
    tag = element.tag
    if element.attrs.get("data-po"):
        return _marked(element)
    if tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        text = inline(tokens(element.children)).strip()
        if not text:
            return []
        block = {"type": "heading", "text": text, "align": _align(element)}
        if _colour(element):
            block["color"] = _colour(element)
        return [block]
    if tag == "p":
        lone = _lone(element)
        if lone is not None and _is_button_link(lone):
            return [_button(lone)]
        if lone is not None and lone.tag == "img":
            return _image(lone)
        return _text_block(tokens(element.children), element)
    if tag == "img":
        return _image(element)
    if tag == "a":
        lone = _lone(element)
        if lone is not None and lone.tag == "img":
            return _image(lone, element.attrs.get("href") or "")
        if _is_button_link(element):
            return [_button(element)]
        return _text_block([element])
    if tag == "hr":
        return [{"type": "divider"}]
    if tag in ("ul", "ol"):
        return _list(element)
    if tag == "table":
        return _table(element)
    if tag in ("tr", "td", "th"):
        raise CannotConvert("row outside a table")
    if tag in CONTAINERS:
        style = element.style()
        text = "".join(_texts(element)).replace("\xa0", " ").strip()
        if "height:1px" in style and not text and not element.elements():
            return [{"type": "divider"}]
        if _has_box(element) and tag == "div":
            return _card(element)
        if not _has_blocks(element):
            return _text_block(tokens(element.children))
        return convert_flow(tokens(element.children))
    raise CannotConvert(f"<{tag}>")


def _image(img, href=""):
    src = (img.attrs.get("src") or "").strip()
    if not src or "{{" in src:
        raise CannotConvert("image address")
    return [{"type": "image", "src": src, "alt": img.attrs.get("alt") or "", "href": _href(href) if href else None}]


def _segment(items):
    """Blocks for one piece, or an html block holding it."""
    try:
        return convert_flow(items, strict=True)
    except CannotConvert:
        source = _source(items).strip()
        return [{"type": "html", "html": source}] if source else []


def convert_flow(items, strict=False):
    """Blocks for a run of nodes and statements. strict: raise instead of keeping a piece as an html block."""
    blocks, buffer = [], []

    def flush():
        if not any(not _blank(i) for i in buffer):
            buffer.clear()
            return
        run = [i for i in buffer]
        buffer.clear()
        meaningful = [i for i in run if not _blank(i)]
        if len(meaningful) == 1 and isinstance(meaningful[0], Element) and _is_button_link(meaningful[0]):
            blocks.extend([_button(meaningful[0])])
            return
        blocks.extend(_text_block(run) if strict else _guard(lambda: _text_block(run), run))

    i = 0
    while i < len(items):
        item = items[i]
        if isinstance(item, tuple):
            flush()
            word = _word(item)
            if word == "if":
                end = _matching(items, i, "if", "endif")
                piece = items[i:end + 1]
                blocks.extend(_conditional(piece, strict))
                i = end + 1
                continue
            if word == "for":
                end = _matching(items, i, "for", "endfor")
                piece = items[i:end + 1]
                if strict:
                    raise CannotConvert("loop outside a table or list")
                blocks.append({"type": "html", "html": _source(piece).strip()})
                i = end + 1
                continue
            raise CannotConvert(f"{word} outside if or for")
        if isinstance(item, Raw):
            flush()
            if strict:
                raise CannotConvert("comment")
            blocks.append({"type": "html", "html": item.text})
        elif isinstance(item, str) or item.tag in INLINE and not (item.tag == "a" and _lone(item) is not None
                                                                   and _lone(item).tag == "img"):
            buffer.append(item)
        else:
            flush()
            blocks.extend(_element(item) if strict else _guard(lambda: _element(item), [item]))
        i += 1
    flush()
    return blocks


def _guard(make, items):
    try:
        return make()
    except CannotConvert:
        source = _source(items).strip()
        return [{"type": "html", "html": source}] if source else []


def _conditional(piece, strict):
    """{% if name %} ... {% endif %}: the blocks inside, each shown only when name has a value."""
    head = IF_RE.match(piece[0][1])
    inner = piece[1:-1]
    nested_else = any(isinstance(t, tuple) and _word(t) in ("else", "elif") for t in _top_level(inner))
    if head and not nested_else:
        try:
            blocks = convert_flow(inner, strict=True)
            if blocks and all(not b.get("when") and b["type"] != "html" for b in blocks):
                for b in blocks:
                    b["when"] = head.group(1)
                return blocks
        except CannotConvert:
            pass
    if strict:
        raise CannotConvert("condition")
    return [{"type": "html", "html": _source(piece).strip()}]


def _top_level(items):
    """Statements of items that aren't inside a nested if/for."""
    depth = 0
    for item in items:
        if isinstance(item, tuple):
            word = _word(item)
            if word in ("if", "for"):
                depth += 1
            elif word in ("endif", "endfor"):
                depth -= 1
            elif depth == 0:
                yield item


def _eyebrows(blocks):
    """A label line (small capitals) right before a heading becomes the heading's label; elsewhere it stays text."""
    out = []
    for n, block in enumerate(blocks):
        if "_eyebrow" not in block:
            out.append(block)
            continue
        colour = block.pop("_eyebrow")
        after = blocks[n + 1] if n + 1 < len(blocks) else None
        if after and after["type"] == "heading" and not after.get("eyebrow") and after.get("when") == block.get("when"):
            after["eyebrow"] = block["text"]
            if colour:
                after["accent"] = colour
            continue
        if colour:
            block["color"] = colour
        block["size"] = "small"
        out.append(block)
    return out


def _merge_html(blocks):
    out = []
    for block in blocks:
        if block["type"] == "html" and out and out[-1]["type"] == "html":
            out[-1]["html"] = out[-1]["html"] + "\n" + block["html"]
        else:
            out.append(block)
    return out


def _unwrap(root):
    """The rows of HTML mode's layout (<tr><td>…</td></tr> per block, maybe in a table) as their cells' contents."""
    items = tokens(root.children)
    kids = [i for i in items if not _blank(i)]
    if len(kids) == 1 and isinstance(kids[0], Element) and kids[0].tag in ("table", "tbody"):
        inner = [c for c in kids[0].children if not _blank(c)]
        if inner and all(isinstance(c, Element) and c.tag in ("tr", "tbody") for c in inner) \
                and not _loops(tokens(kids[0].children)) and len(list(_rows(kids[0]))) > 1:
            rows = list(_rows(kids[0]))
            if all(len(r.elements()) == 1 and r.elements()[0].tag == "td" for r in rows):
                return rows
    if kids and all(isinstance(k, Element) and k.tag == "tr" for k in kids):
        return kids
    return None


def html_to_blocks(source):
    """Blocks for some email HTML. Never loses anything: what has no block stays as an html block."""
    if not (source or "").strip():
        return []
    try:
        root = parse(source)
        rows = _unwrap(root)
        if rows is not None:
            blocks = []
            for row in rows:
                cells = row.elements()
                if len(cells) == 1 and cells[0].tag in ("td", "th"):
                    try:
                        blocks.extend(_row(cells[0]))
                    except CannotConvert:
                        blocks.append({"type": "html", "html": "".join(serialize(c) for c in cells[0].children).strip()})
                else:
                    blocks.append({"type": "html", "html": serialize(row)})
        else:
            blocks = convert_flow(tokens(root.children))
        blocks = _merge_html(_eyebrows(blocks))
        for block in blocks:
            if block["type"] == "html":
                validate_jinja(block["html"])
        return blocks
    except (CannotConvert, TemplateNotAllowed, AssertionError, IndexError, ValueError):
        return [{"type": "html", "html": source.strip()}]


# --------------------------------------------------------------------------- the editor canvas

def _safe_url(url):
    value = re.sub(r"[\x00-\x20]", "", html_lib.unescape(url or "")).lower()
    return not (value.startswith("javascript:") or value.startswith("vbscript:") or
                (value.startswith("data:") and not value.startswith("data:image/")))


def _clean(node, labels):
    if isinstance(node, Raw):
        return ""
    if isinstance(node, str):
        return _tagged(node, labels)
    if node.tag in UNSAFE:
        return ""
    if node.tag == "#root":
        return "".join(_clean(c, labels) for c in node.children)
    attrs = []
    for k, v in node.attrs.items():
        if k.startswith("on") or k in ("srcdoc", "formaction"):
            continue
        if k in ("href", "src", "action", "background", "poster") and not _safe_url(v):
            continue
        attrs.append(f' {k}="{html_lib.escape(v)}"')
    if node.tag in VOID:
        return f"<{node.tag}{''.join(attrs)}>"
    return f"<{node.tag}{''.join(attrs)}>{''.join(_clean(c, labels) for c in node.children)}</{node.tag}>"


_TAG_STYLE = ("display:inline-block;padding:1px 8px;border-radius:8px;font-weight:600;font-size:.92em;"
              "white-space:nowrap;")


def _tagged(text, labels):
    out, pos = [], 0
    pattern = re.compile(r"\{\{-?\s*(.*?)\s*-?\}\}|\{%-?\s*(.*?)\s*-?%\}", re.S)
    for m in pattern.finditer(text):
        out.append(html_lib.escape(text[pos:m.start()], quote=False))
        if m.group(1) is not None:
            name = m.group(1)
            label = (labels or {}).get(name) or name.split(".")[-1].replace("_", " ")
            out.append(f'<span class="po-var" style="{_TAG_STYLE}background:#FFEADB;color:#94461A">'
                       f'{html_lib.escape(str(label))}</span>')
        else:
            out.append(f'<span class="po-stmt" style="{_TAG_STYLE}background:#ECEAE4;color:#5B6170;font-family:monospace">'
                       f'{html_lib.escape(m.group(2))}</span>')
        pos = m.end()
    out.append(html_lib.escape(text[pos:], quote=False))
    return "".join(out)


def editor_html(source, labels=None):
    """An html block as the visual editor's canvas shows it: safe to put in the page, variables as tags."""
    if not (source or "").strip():
        return ('<div style="padding:14px;border:1px dashed #C9C2B6;border-radius:12px;color:#5B6170;'
                'font-family:sans-serif;font-size:14px">HTML</div>')
    return _clean(parse(source), labels)
