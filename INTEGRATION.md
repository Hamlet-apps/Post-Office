# Connecting a building to Post Office

A building is another Hamlet app (Town Hall, Pavilion, Bell Tower). It sends its
email and Telegram messages through Post Office, keeps its lists in step, and,
if it has an app that shows push notifications, delivers the ones Post Office
asks it to. This page is everything a building has to do.

All calls go to `https://<post office>/api/v1/`, speak JSON and carry the
building's key:

    Authorization: Bearer po_bld_...

The building gets its key when an owner connects it from Post Office's
Settings and approves it in the building (section 0). An app without that
approval screen can be given a key by hand instead (Settings, "Use a key
instead"), shown once to be pasted in. A key that is not a building key (an API key with a scope) can
only do what its scope allows: `send` may call `/messages`, `subscribe` may call
`/subscribe`, `all` may do both. Everything else below needs the building key.

Errors always look like this, with a matching HTTP status:

    {"error": {"code": "unknown_template", "message": "No app message template has this key. ..."}}

Limit: 60 requests per second per key. Beyond that the answer is `429` with the
code `throttled`; wait a second and continue.

Ids in addresses and answers are public ids (`p_2041`, `msg_17`), never database keys.

## 0. Let Post Office connect

An owner opens Post Office's Settings, Connected buildings, types your address
and presses Connect. Post Office sends them to your approval screen; they
approve, and Post Office hands your building its key, server to server. Your
building needs three addresses.

### 0a. Discovery: `GET <your address>/.well-known/post-office`

No authentication:

    {"name": "Maple Grove Café", "kind": "pavilion",
     "authorize_url": "/post-office/authorize", "token_url": "/post-office/v1/token"}

`kind` is `town_hall`, `pavilion`, `bell_tower` or `other`. The two addresses may
be full addresses or paths starting with `/`.

### 0b. Approval screen: `GET <authorize_url>`

Post Office sends the owner's browser here with:

| Parameter | |
| --- | --- |
| `callback` | Where to send the browser back: Post Office's `/settings/buildings/callback/` |
| `state` | Send it back unchanged |
| `name` | The organization's name in Post Office, to show |
| `post_office` | Post Office's address, to show |

Ask them to sign in if they are not, and let only people who may change your
settings approve. Show who is asking and its host (from `callback`), and two
buttons. **Approve** redirects to `callback?code=<one-time code>&state=<state>`;
**Cancel** redirects to `callback?error=access_denied&state=<state>`. Keep only a
hash of the code with the callback's host; it works once, for 10 minutes.

### 0c. Receiving the key: `POST <token_url>`

Post Office calls this right after the owner comes back, with JSON:

    {"code": "<the code>", "api_key": "po_bld_...", "api_url": "https://<post office>/api/v1/",
     "name": "Maple Grove Community Centre", "post_office": "https://<post office>"}

Check the code (unused, not expired) and that `api_url` is on the host the
owner approved. Store `api_key` encrypted, with `api_url` and `name`; a new
connection replaces the previous one. Answer `200` with
`{"name": "<your name>", "kind": "pavilion"}`. Answer `400` with
`{"error": {"code": "invalid_code", "message": "..."}}` for a wrong, used or
expired code; Post Office then keeps nothing and says the connection failed.

Post Office saves the key only after your `200`. Connecting a building it
already knows (same host) gives that building a new key; until then the old
one keeps working. Then register your templates (section 1).

### 0d. Starting from your app

Your settings can offer a "Connect to Post Office" button too. Ask for Post
Office's address, then send the browser to:

    GET https://<post office>/settings/buildings/connect/?address=<your address>&return_to=<your settings page>

The owner signs in to Post Office if needed and presses Connect on the form it
opens; the rest is 0b and 0c. Afterwards they come back to `return_to` (only if
it is on your own host) with `?post_office=connected` or `?post_office=failed`
added, for you to show.

## 1. Register your templates

Do this when the building is first connected and again on every deploy. It is
safe to repeat.

    PUT /api/v1/templates

    {"templates": [
      {
        "key": "pavilion.order_confirmation",
        "name": "Order confirmation",
        "fires": "When an order is placed",
        "variables": {
          "customer.first_name": {"label": "first name", "sample": "Olena"},
          "order.number": {"label": "order number", "sample": "#0142"},
          "order.ready_time": {"label": "ready time", "sample": "6:40 PM"},
          "order.items": {"label": "order items", "list": {"name": {}, "quantity": {}, "price": {}}}
        },
        "content": {
          "en": {
            "email": {"subject": "Order {order.number} is in", "blocks": [{"type": "text", "text": "Ready at {order.ready_time}."}]},
            "notification": {"text": "Order {order.number} is in. Ready at {order.ready_time}."}
          }
        }
      }
    ]}

Blocks are what staff edit in the visual editor: `heading` (`text`, `align`,
`color`, and an optional small `eyebrow` label above it in `accent`),
`text` (`text`: line breaks kept, `*bold*`, `_italic_`, `[label](url)`;
`color`, `"size": "small"`),
`button` (`text`, `href`, `color`), `image` (`src`, `alt`, `href`), `card`
(`title`, `text`, `color`), `banner` (a coloured box at the top: `eyebrow`,
`title`, `text`, `color`, `accent`), `date` (a calendar tile: `month`, `day`,
then `title` and `text` beside it, `color`), `chips` (`label`, `items`: one
chip a line, so a variable holding several lines gives one each, `color`),
`divider`, `repeat` (`source`: a list variable; `show`: one entry per
column, a field name such as `"total"` or text with the item's fields such as
`"{qty}× {name}"`; empty when the list holds plain text) and `html` (`html`: a
piece written as code, with the `{{ }}` rules below). Any block may add
`"when": "variable"`: it is left out of emails where that variable is empty.
Colours are `#rrggbb` (words on them turn light or dark by themselves);
`heading` and `banner` take `"font": "serif"` for classic lettering.

Instead of `blocks`, email content may be `"html"`: a fragment of HTML that
Post Office puts inside its own email layout (header, footer, unsubscribe
reason). It may use `{{ variable }}`, `{% for item in list %}...{% endfor %}`
and `{% if variable %}...{% else %}...{% endif %}` (also `not`, `and`, `or`);
nothing else. Subjects use `{variable}`. Post Office turns it into blocks so
staff can edit it visually: headings, paragraphs, button-styled links,
pictures, coloured boxes, `{% for %}` rows and `{% if variable %}` around
blocks become their blocks, and anything else stays as an `html` block, so
nothing is lost. Your colours are kept (headings, text, buttons, boxes), small
grey text stays small and grey, a small capitals line right above a heading
becomes its label, and a coloured table of label rows each followed by a value
becomes a box per label. Other styling gives way to Post Office's.

Two more keys a definition may carry:

- `"essential": true` for a message people need to use their account
  (password resets, confirming an email address). Its email goes out even when
  the person turned email off for your app list. Use it only for those.
- `"kind": "campaign"` registers a starting point for your newsletters instead
  of an app message (section 2b). It may use the same variables; the reader's
  own `{first_name}` works too. Staff see it under your building on the
  Templates page, next to your app messages, and may restyle it.

Your templates, campaign ones included, can't be deleted in Post Office while
you're connected: you send from them. Disconnecting your building removes them.

**Messages your staff write.** When the text comes from a person (a note to a
volunteer, an announcement to an event's team), send it as plain text in a
variable and register a plain template: a text block holding it, which keeps
the paragraphs and line breaks and turns web addresses into links, and a
button if there is a link. Never send HTML in data; Post Office escapes it.

    {"key": "town_hall.event_message", "name": "Message to event volunteers",
     "variables": {"subject": {"label": "subject"}, "message": {"label": "message"}, "link": {"label": "link"}},
     "content": {"en": {"email": {"subject": "{subject}", "blocks": [
       {"type": "text", "text": "{message}"},
       {"type": "button", "text": "Open the event", "href": "{link}"}]}}}}

A bare list of definitions is accepted too. Answer: `{"created": 1, "updated": 0, "kept": 0}`.

Post Office creates templates it does not know and refreshes the ones staff
have not touched. A template staff have customised is never overwritten
(`kept`); your version stays available to them as "Reset to default".

Which forms a message has is decided here: a template with email content goes
out by email, one with notification content goes out on Telegram. App messages
have no push form.

## 2. Send an app message

One recipient per call; send in a loop.

    POST /api/v1/messages

    {
      "template": "pavilion.order_confirmation",
      "to": {"external_id": "cust_511", "email": "olena.k@example.com", "first_name": "Olena", "language": "uk"},
      "data": {"order": {"number": "#0142", "ready_time": "6:40 PM",
                         "items": [{"name": "Borscht", "quantity": 2, "price": "$9.00"}]}},
      "idempotency_key": "order-0142-confirmation"
    }

Answer: `202` with `{"id": "msg_17", "channels": ["email", "telegram"]}`.
`channels` lists where the message is going. An empty list means the person
could not be reached (no usable address, or they turned the channel off);
`GET /messages/{id}` says why.

- `idempotency_key` is required. Sending the same key again returns the first
  answer and sends nothing, so retry freely after a timeout.
- `to` is matched by your `external_id` first, then by `email`. Someone Post
  Office has not seen is created. `to` needs at least one of the two.
  `last_name` and `attributes` (an object) are accepted as well.
- `language` is used only when the person has no language yet. After that the
  person's own choice wins.
- The person is put on your app list automatically: your first one, or the one
  named in `"list": "staff"` (one of your app lists, section 3). Name it when
  you keep more than one, such as customers and staff. If their language is not
  written, they get the default language: service messages are never dropped.

To see what happened:

    GET /api/v1/messages/msg_17

    {"id": "msg_17", "template": "pavilion.order_confirmation", "to": "p_2041", "created_at": "...",
     "channels": [{"channel": "email", "state": "sent", "language": "en", "used_fallback": true,
                   "error": "", "sent_at": "2026-11-20T02:40:11+00:00"}]}

States: `queued`, `sending`, `sent`, `opened`, `clicked`, `failed`, `skipped`.
`error` is a sentence written for staff. Temporary failures are retried after
1, 5, 30 and 120 minutes before a message becomes `failed`.

## 2b. Send a newsletter

Newsletters (a new event, the monthly menu) are campaigns: they go to campaign
lists, carry an unsubscribe link and count opens and clicks, like the ones
staff write in Post Office. Start one from a campaign template you registered
(`"kind": "campaign"`, section 1):

    POST /api/v1/campaigns

    {
      "template": "pavilion.event_open",
      "name": "New event: Trivia night",
      "lists": ["maple-grove-news", "cultural-events"],
      "data": {"event": {"title": "Trivia night", "when": "Friday, 7 PM"}, "link": "https://..."},
      "send": "now",
      "idempotency_key": "event-44-announced"
    }

`data` fills the template's variables for every reader. Values that differ by
language (dates, words your app translates) go in `"by_language"`:
`{"title": "Trivia night", "by_language": {"en": {"when": "Friday, 7 PM"}, "uk": {"when": "пʼятниця, 19:00"}}}`.
Each reader gets their language's values over the rest (else the default
language's).

Answer: `201` with `{"id": "cmp_9", "state": "scheduled", "name": "...", "lists": [...], "scheduled_at": "...",
"url": "https://<post office>/campaigns/cmp_9/", "problems": []}`.

- Instead of a template, or over some of its languages, you may write the
  newsletter yourself: `"content": {"en": {"email": {"subject": "...", "html": "..."}}, "uk": {...}}`
  (the same shape as a template's content in section 1; `name` is then
  required). Languages Post Office doesn't write are left out and listed in
  the answer's `skipped_languages`; their readers get the default language.
  Use this when your wording changes with every send, such as an
  event's details in each language. Post Office still adds its layout, the
  unsubscribe footer and click tracking.
- `lists` are lists you may use (`GET /lists`, section 3): campaign lists
  (yours and the ones staff made) and your own app lists. A campaign list
  reaches the people who joined it; an app list is an update to everyone on it
  (Town Hall's new events), so never send marketing there. With `"push"` in
  `channels` it also reaches the people who turned on your app's notifications
  on that list (section 4).
- `send` is `"now"` (the default; it starts straight away), `"draft"` (staff
  look it over and send it from Post Office) or a date and time to schedule it.
- `channels` defaults to `["email"]`. The default newsletter sender sends it.
- A campaign that cannot go out yet (no newsletter sender set up, nothing
  written in the default language) stays a draft and `problems` says why;
  staff finish it in Post Office.
- The same `idempotency_key` again answers the same campaign.

## 3. Keep your lists in step

An app list is private to your building (volunteers, a store's customers) and
carries your own messages: receipts, order updates, shift reminders, password
resets. A campaign list is one people choose to join, and it is where
marketing goes: a store picks one (made by staff, such as "Culinary events", or
made by the app) for its news, and adds the people who tick its marketing box.
Someone who already joined it elsewhere (a signup form at an event) is the same
person, on the list once.

The lists you can use, your own and the campaign lists staff made (people can
join those from the signup form, and you can add the people who agree in your
app):

    GET /api/v1/lists   ->  {"lists": [{"slug": "cultural-events", "kind": "campaign", "name": {"en": "..."},
                                        "description": {}, "owner": "staff", "members": 120}, ...]}

`owner` is `you` or `staff`. Offer the campaign lists when the person setting
your app up picks where its newsletters go.

Create or rename a list (safe to repeat; `kind` is `app` or `campaign` and
cannot change later; `name` and `description` may be text or an object keyed by
language code):

    PUT /api/v1/lists/volunteers

    {"name": {"en": "Volunteers", "uk": "Волонтери"}, "kind": "app"}

Add or update a person:

    PUT /api/v1/lists/volunteers/members/vol_88

    {"email": "taras.melnyk@example.com", "first_name": "Taras", "language": "uk",
     "attributes": {"volunteer_since": "2024"}}

Answer: `{"person": "p_2052", "list": "volunteers", "external_id": "vol_88", "channels": {"email": "on", "telegram": "on"}}`.
By default the person is switched on for email (when they have an address) and
Telegram; send `"channels": ["email"]` to choose. A channel the person turned
off themselves stays off unless you name it in `channels`.

Remove a person:

    DELETE /api/v1/lists/volunteers/members/vol_88      ->  204

### Campaign lists need consent

For a building-owned campaign list the body must also carry what the person
agreed to, because newsletters need provable consent:

    PUT /api/v1/lists/pavilion-news/members/cust_511

    {"email": "olena.k@example.com", "first_name": "Olena", "channels": ["email"],
     "consent": {"wording": "Send me Pavilion offers by email.", "given_at": "2026-11-02T18:40:00Z", "ip": "203.0.113.9"}}

Without `consent` (its `wording` and `given_at`) the call is refused with `422`
and the code `consent_required`. Never send consent the person did not give:
the box they tick must not be pre-ticked.

`GET` on the same address answers where they are, such as
`{"list": "maple-grove-news", "external_id": "cust_511", "channels": {"email": "off"}}`
(`{}` when they are not on it): read it before showing a newsletter switch, since
people unsubscribe in Post Office.

The same works on a campaign list staff made. Send the time the person really
ticked the box as `given_at`: someone who unsubscribed after that time stays
unsubscribed (the answer says `"off"`), so syncing everyone again never brings
back people who left. Only a newer yes does.

Each person manages every list, yours and everyone else's, on one preferences
page. Link to it from your app instead of keeping your own newsletter switch
in step (the link below).

`DELETE` on a campaign list switches the person's subscriptions to that list
off rather than erasing them, so the record that they left is kept.
`?channel=email` turns off just that channel: use it when someone unticks your
marketing box, so a Telegram they joined with elsewhere stays.

To let a person manage everything themselves, link them to their preferences
page (the id is your own id for the person, or a Post Office id):

    GET /api/v1/people/cust_511/preferences-link   ->  {"person": "p_2041", "url": "https://<post office>/p/..."}

## 4. Push notifications

Post Office never talks to phones. For newsletters and announcements only, it
asks your app to deliver. Order and shift notifications stay inside your app
and do not pass through Post Office. Offer one push channel for your whole app
(Pavilion's is "News and offers", Town Hall's "Notifications"). Push is a
channel, not a list: it rides on a list you already use, next to email and
Telegram: a store's news list (the campaign list it picked), or your app list
when what you send there is updates (Town Hall's users). A campaign to that
list reaches each person on the channels they chose: by email if they are on
it by email, as a notification if they turned it on in your app (4b), or both.

### 4a. Set up your channel

A connected building sets up its channel with its own key, once per
connection (calling it again updates it and keeps the secret):

    PUT /api/v1/push-apps/news

    {"label": "News and offers", "endpoint": "/post-office/v1/push", "list": "culinary-events"}

    ->  {"audience": "news", "label": "News and offers",
         "endpoint": "https://pavilion.maplegrove.example/post-office/v1/push",
         "list": "culinary-events", "secret": "...", "members": 0}

- The audience in the address is a short slug you choose.
- `endpoint` is where Post Office posts deliveries (4c): a full address, or a
  path on your building's address.
- `list` is the list the channel belongs to: one of yours, or a campaign list
  staff made. You may leave it out when you have only one app list. Post Office
  makes no list for it. Sending another list later moves the channel there with
  its members, and takes push off the list it left.
- Keep `secret`: deliveries are signed with it.

An app that isn't a connected building can still be added by an owner from
Channels, "Connect an app", which reads this from
`GET <your address>/api/post-office` with no authentication:

    {"name": "Pavilion", "kind": "pavilion", "notification_endpoint": "/api/notifications",
     "audiences": [{"audience": "offers-and-news", "label": "Offers and news"}],
     "secret": "a long random string"}

There `secret` is optional; without it the owner copies the one Post Office
makes from the Channels screen ("Show the shared secret").

### 4b. Tell Post Office who has a device for it

Two switches decide whether a notification rings, and they belong to different
places:

- **Which devices.** Your app keeps that (Pavilion has a switch per device).
  Tell Post Office whether the person has at least one device that takes this
  audience: that makes them a *member*.
- **Whether they want it at all.** That is their push box on the channel's list,
  on Post Office's preferences page, and only they change it. A campaign reaches
  a member's devices only while that box is ticked.

When someone gets their first device for an audience, or anything changes:

    PUT /api/v1/push-apps/offers-and-news/members/cust_511

    {"email": "olena.k@example.com", "first_name": "Olena", "language": "uk"}

    ->  {"person": "p_2041", "audience": "offers-and-news", "external_id": "cust_511", "push": "on"}

The body may be `{}` for a person Post Office already knows by that id. The
first `PUT` for a person ticks their push box, with consent: the body may carry
`"consent": {"wording": "...", "given_at": "...", "ip": "..."}`; when it does
not, Post Office records that they allowed notifications for that audience in
your app. Later ones never change the box, so a device switched on in your app
does not undo a "no" given on the preferences page. `push` in the answer says
where the box stands: when it is `"off"`, tell the person in your app that these
notifications are off in their preferences (and link there, section 5).

When they have no device for it any more:

    DELETE /api/v1/push-apps/offers-and-news/members/cust_511     ->  204

This leaves their push box as it is: a device switched on again rings again.

**Their choice, back to you.** When a member's push box changes (their
preferences page, an unsubscribe, staff), Post Office posts it to your
`notification_endpoint`, signed like a delivery (4c):

    {"type": "preferences", "audience": "offers-and-news", "idempotency_key": "pref_...",
     "people": [{"external_id": "cust_511", "push": "off"}]}

Answer `200`. Keep it with the person: a channel on your app list (your own
order or shift notifications) is how they turn those off too, so hold back the
notifications you send yourself while it is `"off"`. It is sent once, without
retries; the answer to your next `PUT` carries the same state.

### 4c. Delivery: `POST <notification_endpoint>`

When a campaign uses your audience, Post Office posts batches of up to 500
notifications, one request at a time (a body with `"type": "preferences"` is the
choice in 4b, not a delivery):

    POST https://pavilion.maplegrove.example/api/notifications
    Content-Type: application/json
    X-PostOffice-Signature: sha256=<hex HMAC-SHA256 of the raw body with the shared secret>

    {
      "audience": "offers-and-news",
      "idempotency_key": "cmp_88:push:5121",
      "messages": [
        {"external_id": "cust_511", "title": "Maple Grove Community Centre",
         "body": "Holiday market on Sat, Dec 12...", "url": "https://maplegrove.example/calendar"}
      ]
    }

What you must do:

1. Check the signature against the raw request body before parsing it. In Python:

       expected = "sha256=" + hmac.new(secret.encode(), request.body, hashlib.sha256).hexdigest()
       if not hmac.compare_digest(expected, request.headers["X-PostOffice-Signature"]): return 401

2. Deliver each message to the devices of `external_id`. `body` is plain text of
   at most 150 characters; `url` may be empty.
3. Treat `idempotency_key` as "seen before": the same key again is the same
   batch being retried, so do not notify people twice. Each batch of a large
   campaign has its own key (the campaign, `push`, and a batch number).
4. Answer `200` with who you took and who you could not serve:

       {"accepted": ["cust_511"], "rejected": []}

   Accepted becomes "delivered" in the Outbox; rejected, or left out of both
   lists, becomes "failed".

A `5xx` answer, a `429` or no answer within 15 seconds is retried after 1, 5,
30 and 120 minutes. Any other `4xx` fails the batch at once (a `401` or `403`
tells staff to check the shared secret). "Send a test" on the Channels screen
posts a signed request with an empty `messages` list; answer it like any other.

## 5. Other endpoints

Signup from your own website form (needs a key with the `subscribe` scope, or
the building key). Consent must be literally `true` and the wording the person
saw must be sent:

    POST /api/v1/subscribe

    {"email": "priya@example.com", "first_name": "Priya", "language": "en", "lists": ["newsletter"],
     "telegram": false, "consent": true, "wording": "Yes, send me the Maple Grove newsletter."}

The answer is `{"ok": true, "already_subscribed": false}`. `already_subscribed` is `true`
when the address already gets every list asked for: nothing changed, and Post Office emailed
it a link to its preferences, so your form can say "you are already signed up" instead of
"check your inbox". An address Post Office knows that asked for a list it does not get yet
is sent the confirmation email, like a new one.

Add `"attributed_to": "taras@example.com"` (any text up to 200 characters) to say who brought
the person in, like the `?attr=` of a signup link. It is kept on a new person only, shows on
their page, and Switchboard's "Someone new signed up" carries it.

Messages, with buttons, to the chat a Telegram command came from: section 6.

Uptime check, no key needed:

    GET /api/v1/health   ->  {"ok": true}

## 6. Telegram commands: messages and buttons

When someone sends a bot command that Post Office passes to your address, the
command's payload carries a `messages_url`. (A command passed to a Switchboard
workflow needs none of this: the workflow uses its "Reply in the chat" and
"Send buttons and wait for a choice" steps, which do the same.)

    {"command": "shifts", "text": "/shifts", "arguments": [], "bot": "MapleGroveBot",
     "person": {"id": "p_2041", "first_name": "Taras", "language": "uk", "telegram_id": 48213377},
     "messages_url": "https://<post office>/api/v1/commands/log_91/messages?token=..."}

Your answer to the command itself can be the reply (plain text, or JSON with a
`reply`, `text` or `message` field). To say more, later or with buttons, post to
`messages_url`. The token in it is the only key needed (a key with the `send`
scope works too, without the token). The conversation stays open for 24 hours
after the command or after the last button pressed; after that the answer is
`409` with the code `conversation_closed`.

### 6a. Send a message: `POST <messages_url>`

    {"text": "Which *shifts*?",
     "buttons": [[{"label": "Mine", "value": "mine"}, {"label": "All", "value": "all"}],
                 [{"label": "Open the calendar", "url": "https://maplegrove.example/calendar"}]],
     "callback_url": "https://your.app/telegram/pressed",
     "context": {"run": "r_81", "step": "pick"},
     "keep_buttons": false}

| Field | |
| --- | --- |
| `text` | Required, up to 4096 characters. `*bold*`, `_italic_` and `[label](url)` work |
| `buttons` | Optional. Rows of buttons (a list of lists), or a flat list for one button per row. At most 30 buttons, 10 rows, 8 to a row |
| button `label` | 1 to 64 characters, shown on the button |
| button `value` | 1 to 200 characters. Pressing the button posts it to `callback_url` (6b) |
| button `url` | Instead of `value`: a link the button opens (http, https or tg). Telegram refuses links to `localhost` or an IP address |
| `callback_url` | Where presses go. Required when a button has a `value`. Must not be a private address unless Post Office allows that (`ALLOW_PRIVATE_TARGETS`) |
| `context` | Optional, any JSON up to 4000 characters, sent back with every press (a run id, the step a menu belongs to) |
| `keep_buttons` | Optional, default `false`: once a button is pressed the buttons go away and later presses do nothing. `true` keeps them, and every press is sent |
| `edit` | Optional: the `id` of a message sent earlier in this conversation. This message then takes its place (text and buttons), the way a menu moves between screens |

Answer: `201` with `{"id": "tgm_12"}` (`200` for an `edit`). A bad request is
`400` with the code `invalid` and nothing is sent. `410` with the code
`telegram_refused` means the person blocked the bot; `502` with the same code
means Telegram refused it for another reason (the message says which).

### 6b. A button press: `POST <callback_url>`

    Content-Type: application/json
    X-PostOffice-Signature: sha256=<hex HMAC-SHA256 of the raw body, keyed with the token from messages_url>

    {"type": "button", "message": "tgm_12", "value": "mine", "label": "Mine",
     "context": {"run": "r_81", "step": "pick"},
     "command": "shifts", "bot": "MapleGroveBot",
     "person": {"id": "p_2041", "first_name": "Taras", "language": "uk", "telegram_id": 48213377},
     "messages_url": "https://<post office>/api/v1/commands/log_91/messages?token=...",
     "pressed_at": "2026-12-17T09:30:00+00:00"}

Check the signature against the raw body before trusting it. Answer within 10
seconds with a `2xx`. Its body may be the reply, read like the command's answer
(empty sends nothing); or answer empty and post to `messages_url` (for example
an `edit` of `tgm_12` with the next screen). No answer, or any other status,
sends the person the bot's "not working right now" text. A press is sent once;
it is not retried.

A menu with branches, then, is a message whose buttons carry one `value` per
branch, and the press's `value` (with the `context` you gave) says which branch
to take.

