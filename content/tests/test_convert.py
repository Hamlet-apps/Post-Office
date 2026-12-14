"""Moving between the HTML editor and the visual one never loses the email: HTML becomes blocks (what has no block
stays a piece of HTML), and blocks become HTML that reads back as the same blocks."""
import json

import pytest
from django.urls import reverse

from campaigns.models import Campaign
from content.convert import editor_html, html_to_blocks
from content.models import Content, get_content
from content.render import blocks_to_editable_html, blocks_to_text, build_context, render_blocks, render_email
from content.services import clean_blocks, register_templates

pytestmark = pytest.mark.django_db

EVERY_BLOCK = [
    {"id": "a", "type": "heading", "text": "Hi {first_name}", "align": "center"},
    {"id": "b", "type": "text", "text": "Line *one*\nline _two_ [here]({link})\n\nSecond paragraph"},
    {"id": "c", "type": "button", "text": "See it", "href": "{link}"},
    {"id": "d", "type": "image", "src": "https://maplegrove.example/a.png", "alt": "The hall", "href": "https://maplegrove.example"},
    {"id": "e", "type": "card", "title": "Where", "text": "{place}"},
    {"id": "f", "type": "card", "title": "", "text": "{message}", "when": "message"},
    {"id": "g", "type": "divider"},
    {"id": "h", "type": "repeat", "source": "items", "show": ["{qty}× {name}", "total"]},
    {"id": "i", "type": "repeat", "source": "shifts", "show": []},
    {"id": "j", "type": "html", "html": "<table><tr><td>Left</td><td>{{ right }}</td></tr></table>"},
    {"id": "k", "type": "banner", "eyebrow": "✦ Extra hours", "title": "Come by", "text": "{store} opens late.",
     "color": "#1F4A3A", "accent": "#F2A93B", "font": "serif"},
    {"id": "l", "type": "date", "month": "{month}", "day": "{day}", "title": "{date}", "text": "{times}"},
    {"id": "m", "type": "chips", "label": "Open for", "items": "{channels}\nCatering"},
    {"id": "n", "type": "heading", "text": "{title}", "align": "left", "font": "serif", "eyebrow": ""},
    {"id": "q", "type": "heading", "text": "{event}", "align": "left", "color": "#00434D", "eyebrow": "You're invited",
     "accent": "#AC3509"},
    {"id": "r", "type": "text", "text": "Can't make it? Cancel from the event page.", "color": "#3A5454", "size": "small"},
    {"id": "o", "type": "button", "text": "See the menu →", "href": "{link}", "color": "#F2A93B"},
    {"id": "p", "type": "card", "title": "Where", "text": "{where}", "color": "#FBF5EA"},
]

# What Pavilion registers (its emails as HTML with Jinja)
PAVILION_RECEIPT = (
    '<h1 style="font-size:24px">Thanks for your order</h1>\n'
    '<p style="color:#5B6A62;font-size:13px">Order #{{ number }} · {{ when }}</p>\n'
    '<table style="width:100%">{% for item in items %}<tr><td>{{ item.qty }}× {{ item.name }}</td>'
    '<td style="text-align:right">{{ item.total }}</td></tr>{% endfor %}{% for item in totals %}<tr><td>{{ item.label }}</td>'
    '<td>{{ item.value }}</td></tr>{% endfor %}</table>\n'
    '{% if message %}<div style="padding:12px;background:#F1F4F2">{{ message }}</div>{% endif %}'
    '<ul>{% for item in changes %}<li>{{ item }}</li>{% endfor %}</ul>\n'
    '<p><a href="{{ order_url }}" style="display:inline-block;padding:12px 22px;background:#F4A93B">Review the changes</a></p>'
)


def _plain(blocks):
    return [{k: v for k, v in b.items() if k != "id"} for b in blocks]


def test_every_block_comes_back_the_same_from_html():
    html = blocks_to_editable_html(EVERY_BLOCK)
    assert "{{ link }}" in html and 'href="#"' not in html  # placeholder links survive
    assert "{% for item in items %}" in html and "{% if message %}" in html
    assert _plain(html_to_blocks(html)) == _plain(EVERY_BLOCK)


def test_a_buildings_html_becomes_visual_blocks():
    blocks = _plain(html_to_blocks(PAVILION_RECEIPT))
    assert blocks == [
        {"type": "heading", "text": "Thanks for your order", "align": "left"},
        {"type": "text", "text": "Order #{number} · {when}", "color": "#5B6A62", "size": "small"},  # its grey kept
        {"type": "repeat", "source": "items", "show": ["{qty}× {name}", "total"]},
        {"type": "repeat", "source": "totals", "show": ["label", "value"]},
        {"type": "card", "title": "", "text": "{message}", "color": "#F1F4F2", "when": "message"},
        {"type": "repeat", "source": "changes", "show": []},
        {"type": "button", "text": "Review the changes", "href": "{order_url}", "color": "#F4A93B"},
    ]


def test_what_has_no_block_stays_as_html_and_nothing_is_lost():
    source = ('<h2>Our week</h2><table><tr><td>Mon</td><td>{{ mon }}</td></tr><tr><td>Tue</td><td>{{ tue }}</td></tr></table>'
              '{% if vip %}<p>Hello VIP</p>{% else %}<p>Hello</p>{% endif %}')
    blocks = html_to_blocks(source)
    assert blocks[0] == {"type": "heading", "text": "Our week", "align": "left"}
    kept = "".join(b["html"] for b in blocks if b["type"] == "html")
    assert "<td>{{ mon }}</td>" in kept and "{% else %}" in kept and "Hello VIP" in kept
    context = build_context(None, {"mon": "Choir", "tue": "Quilting", "vip": True}, {})
    sent = render_email(Content(language="en", form="email", subject="x", blocks=blocks), context).html
    assert "Choir" in sent and "Quilting" in sent and "Hello VIP" in sent and ">Hello<" not in sent


def test_html_that_cannot_be_read_stays_whole():
    source = "<p>{% for x in xs %}{{ x }}</p>"  # a loop that never ends
    assert html_to_blocks(source) == [{"type": "html", "html": source}]


def test_the_canvas_shows_html_blocks_without_scripts():
    shown = editor_html('<p onclick="steal()">Hi {{ name }}</p><script>steal()</script><a href="javascript:steal()">x</a>'
                        '{% if vip %}<b>VIP</b>{% endif %}', {"name": "first name"})
    assert "script" not in shown and "onclick" not in shown and "javascript:" not in shown
    assert ">first name</span>" in shown and ">if vip</span>" in shown


def test_blocks_only_show_when_their_variable_has_a_value():
    content = Content(language="en", form="email", subject="x", blocks=[
        {"id": "a", "type": "text", "text": "Always"},
        {"id": "b", "type": "card", "title": "", "text": "Note: {message}", "when": "message"},
    ])
    without = render_email(content, build_context(None, {"message": ""}, {})).html
    with_note = render_email(content, build_context(None, {"message": "Bring chairs"}, {})).html
    assert "Note:" not in without and "Note: Bring chairs" in with_note


def test_campaign_data_can_be_written_per_language():
    data = {"link": "https://x", "by_language": {"en": {"when": "Saturday"}, "uk": {"when": "Субота"}}}
    assert build_context(None, data, {}, language="uk")["when"] == "Субота"
    assert build_context(None, data, {}, language="fr")["when"] == "Saturday"  # the default language's
    assert build_context(None, data, {}, language="uk")["link"] == "https://x"


def test_registered_html_opens_in_the_visual_editor(pavilion):
    register_templates(pavilion, [{"key": "pavilion.receipt", "name": "Receipt",
                                   "content": {"en": {"email": {"subject": "Receipt", "html": PAVILION_RECEIPT}}}}])
    content = Content.objects.get(template__key="pavilion.receipt")
    assert content.mode == "visual" and content.html == ""
    assert [b["type"] for b in content.blocks] == ["heading", "text", "repeat", "repeat", "card", "repeat", "button"]


def _save(client, owner, **data):
    url = reverse("content:editor_save", args=[owner.public_id])
    return client.post(url, data=json.dumps(data), content_type="application/json").json()


def test_switching_back_from_unchanged_html_gives_the_same_blocks(editor_client):
    campaign = Campaign.objects.create(name="December")
    blocks = [b for b in EVERY_BLOCK if b["type"] != "repeat"]
    Content.objects.create(campaign=campaign, language="en", form="email", subject="x", blocks=blocks)
    html = blocks_to_editable_html(blocks)
    assert _save(editor_client, campaign, lang="en", form="email", html=html)["ok"]  # typed in the HTML view
    assert get_content(campaign, "en", "email").mode == "html"
    answer = _save(editor_client, campaign, lang="en", form="email", html=html, mode="visual", from_html=True)
    assert answer["ok"] and answer["mode"] == "visual"
    content = get_content(campaign, "en", "email")
    assert content.blocks == clean_blocks(blocks, allow_repeat=True) and content.html == ""  # ids and all


def test_switching_back_from_changed_html_reads_it_into_blocks(editor_client):
    campaign = Campaign.objects.create(name="December")
    Content.objects.create(campaign=campaign, language="en", form="email", subject="x", mode="html",
                           html="<h1>Old</h1>")
    html = ("<h1>Carols night</h1><p>Hi {{ first_name }}, join us.</p>"
            "<table>{% for row in rows %}<tr><td>{{ row.name }}</td></tr>{% endfor %}</table>")
    answer = _save(editor_client, campaign, lang="en", form="email", html=html, mode="visual", from_html=True)
    assert answer["ok"]
    blocks = _plain(get_content(campaign, "en", "email").blocks)
    assert blocks[:2] == [{"type": "heading", "text": "Carols night", "align": "left", "font": "", "color": "",
                           "eyebrow": "", "accent": ""},
                          {"type": "text", "text": "Hi {first_name}, join us.", "color": "", "size": ""}]
    # campaigns have no repeating lists: the loop stays as HTML instead of being dropped
    assert blocks[2]["type"] == "html" and "{% for item in rows %}" in blocks[2]["html"]


def test_an_html_block_with_a_mistake_is_refused(editor_client):
    campaign = Campaign.objects.create(name="December")
    answer = _save(editor_client, campaign, lang="en", form="email",
                   blocks=[{"id": "x", "type": "html", "html": "{{ name|upper }}"}])
    assert not answer["ok"] and answer["field"] == "block" and answer["block"] == "x"


def test_a_banner_keeps_its_colours_when_its_words_are_changed_in_html():
    blocks = clean_blocks([{"type": "banner", "eyebrow": "News", "title": "Come by", "text": "",
                            "color": "#1F4A3A", "accent": "#F2A93B", "font": "serif"}])
    html = blocks_to_editable_html(blocks).replace("Come by", "Come <b>on</b> in")
    banner = clean_blocks(html_to_blocks(html))[0]
    assert (banner["type"], banner["title"], banner["color"], banner["accent"], banner["font"]) == \
        ("banner", "Come *on* in", "#1F4A3A", "#F2A93B", "serif")


def test_designed_blocks_send_with_their_colours_and_words():
    blocks = clean_blocks([
        {"type": "banner", "eyebrow": "Extra hours", "title": "{title}", "color": "#1F4A3A", "accent": "#F2A93B"},
        {"type": "date", "month": "DEC", "day": "19", "title": "{date}", "text": "5 PM – 9 PM"},
        {"type": "chips", "label": "Open for", "items": "{channels}"},
        {"type": "chips", "label": "Nothing", "items": "{none}"},
        {"type": "button", "text": "Go", "href": "https://maplegrove.example", "color": "#F2A93B"},
    ])
    context = {"title": "Carols", "date": "Saturday, December 19", "channels": "✓ Dine-in\n✓ Pickup", "none": ""}
    html = render_blocks(blocks, context)
    assert "background:#1F4A3A" in html and "color:#FFFFFF" in html  # light words on the dark banner
    assert "Carols" in html and "Saturday, December 19" in html and "DEC" in html
    assert html.count("✓") == 2 and "Nothing" not in html  # one chip a line; no chips, no block
    assert "background:#F2A93B" in html and "data-po" not in html
    text = blocks_to_text(blocks, context)
    assert "CAROLS" in text and "Open for\n✓ Dine-in, ✓ Pickup" in text


def test_colours_that_are_not_colours_are_dropped():
    block = clean_blocks([{"type": "button", "text": "Go", "href": "#", "color": "red;background:url(x)"}])[0]
    assert block["color"] == ""


# How Town Hall writes its emails (brand colours inline)
TOWN_HALL_INVITATION = (
    '<p style="margin:0 0 6px;font-size:13px;font-weight:700;text-transform:uppercase;color:#ac3509">You\'re invited</p>\n'
    '<h1 style="font-size:26px;font-weight:800;color:#00434d">{{ event }}</h1>\n'
    '<p style="margin:0 0 16px;font-weight:600;color:#3a5454">{{ role }} &middot; {{ date }}</p>\n'
    '<div style="padding:16px 20px;border-radius:16px;background-color:#dff1f0;white-space:pre-line">{{ message }}</div>\n'
    '<table role="presentation" style="width:100%;border-radius:16px;background-color:#dff1f0">\n'
    '<tr><td style="padding:16px 20px 4px;text-transform:uppercase;color:#3a5454">Hours logged</td></tr>\n'
    '<tr><td style="padding:0 20px 12px">{{ hours }}</td></tr>\n'
    '{% if points %}<tr><td style="text-transform:uppercase">Impact points earned</td></tr>\n'
    '<tr><td>{{ points }}</td></tr>{% endif %}\n</table>\n'
    '<table role="presentation"><tr><td style="border-radius:999px;background-color:#ac3509"><a style="display:inline-block;'
    'padding:14px 28px;color:#ffffff" href="{{ link }}">View invitation</a></td></tr></table>\n'
    '<p style="margin:20px 0 0;font-size:14px;color:#3a5454">Can\'t make it? Cancel from the event page.</p>'
)


def test_an_apps_colours_labels_and_detail_boxes_are_kept():
    assert _plain(html_to_blocks(TOWN_HALL_INVITATION)) == [
        {"type": "heading", "text": "{event}", "align": "left", "color": "#00434D", "eyebrow": "You're invited",
         "accent": "#AC3509"},
        {"type": "text", "text": "*{role} · {date}*", "color": "#3A5454"},
        {"type": "card", "title": "", "text": "{message}", "color": "#DFF1F0"},
        {"type": "card", "title": "Hours logged", "text": "{hours}", "color": "#DFF1F0"},
        {"type": "card", "title": "Impact points earned", "text": "{points}", "color": "#DFF1F0", "when": "points"},
        {"type": "button", "text": "View invitation", "href": "{link}", "color": "#AC3509"},
        {"type": "text", "text": "Can't make it? Cancel from the event page.", "color": "#3A5454", "size": "small"},
    ]
