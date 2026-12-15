# Changelog

Release Please adds each new release at the top of this file, from the `feat:` and `fix:` commits since the last one.

## [0.3.0](https://github.com/Hamlet-apps/Post-Office/compare/v0.2.0...v0.3.0) (2026-12-15)


### ⚠ BREAKING CHANGES

* **push:** a push member DELETE no longer turns a person's push off and a PUT no longer turns it back on. Apps should accept {"type": "preferences"} posts on their notification endpoint (INTEGRATION.md §4b).
* **people:** apps that sent "news" on app list members must put the people who agree to marketing on a campaign list instead. Run migrate (people 0003 drops the field that recorded it).

### Features

* **channels:** find emails that did not arrive, before and after sending ([188dc3e](https://github.com/Hamlet-apps/Post-Office/commit/188dc3ee7569c9efd3cbd5fed230e2d1e75742b4))
* **people:** marketing goes to campaign lists; an app's own list is for its own messages ([82149ae](https://github.com/Hamlet-apps/Post-Office/commit/82149ae57bf43b2cfefcb1d984341054c0b7c6b2))
* **push:** the push box on the preferences page is the master switch for every device ([bcedf1c](https://github.com/Hamlet-apps/Post-Office/commit/bcedf1c4fb2728262b1018c8aeda1027c128962c))


### Bug Fixes

* **editor:** a deleted block disappears from the preview straight away ([f1cf783](https://github.com/Hamlet-apps/Post-Office/commit/f1cf783fc598f769538486767ae1336a192f19fb))
* **people:** the push box can be ticked before a device, and app lists don't ask for consent ([fb2c048](https://github.com/Hamlet-apps/Post-Office/commit/fb2c0482673ce9584777040178c431d5818ba55f))

## [0.2.0](https://github.com/Hamlet-apps/Post-Office/compare/v0.1.0...v0.2.0) (2026-12-15)


### Features

* **api:** a connected building sets up its push channel with its own key ([ae310a7](https://github.com/Hamlet-apps/Post-Office/commit/ae310a771bd5585bd8d42f1da6882cb04423e411))
* **api:** apps can ask whether someone is on a list ([9372ffb](https://github.com/Hamlet-apps/Post-Office/commit/9372ffb5730f9ab5f47def2deefbe06b9824024f))
* **api:** apps can send newsletters and keep customers and staff on separate lists ([c22c231](https://github.com/Hamlet-apps/Post-Office/commit/c22c231ac3c829ae595cad5f61abe5002500df8c))
* **api:** apps can write a newsletter's content themselves when they start it ([13c99a3](https://github.com/Hamlet-apps/Post-Office/commit/13c99a3f358b67a70f8253f1b5a47a74b805dd76))
* **campaigns:** an app's push notifications are a channel of its own list ([7c3d2f0](https://github.com/Hamlet-apps/Post-Office/commit/7c3d2f03e9cf4fd18607777702262b8708a7c1fb))
* **settings:** connect a building with one button instead of pasting a key ([daec11c](https://github.com/Hamlet-apps/Post-Office/commit/daec11c89eb99bbcb6bcebae4c40ea90499937a2))
* **templates:** a building's campaign templates sit with that building and can't be deleted ([bb14ae0](https://github.com/Hamlet-apps/Post-Office/commit/bb14ae03024ca4daef12486a655fffbfd923c4cd))
* **templates:** an app's email keeps its colours when it opens in the visual editor ([815d566](https://github.com/Hamlet-apps/Post-Office/commit/815d566e945a79e0aa161fc280026d4d61aa8cf5))
* **templates:** banner, date and chips blocks, and colours for buttons, boxes and headings ([c81a68c](https://github.com/Hamlet-apps/Post-Office/commit/c81a68cf10c8b657bd79284ea15f44ecfbaa6f98))
* **templates:** HTML templates can show parts only when a value is set ([ea06b8e](https://github.com/Hamlet-apps/Post-Office/commit/ea06b8efde0a48463178d3c18bdc54e2993c943b))
* **templates:** switch between the visual and HTML editors without losing the email ([db7670d](https://github.com/Hamlet-apps/Post-Office/commit/db7670dada057d3bcb60bf046518dbf9638cd0f4))


### Bug Fixes

* **api:** a campaign an app sends "now" starts straight away ([bb93f0b](https://github.com/Hamlet-apps/Post-Office/commit/bb93f0b7f921e5ef7c897e072027a1a018f3d38a))
* **api:** a newsletter written in a language Post Office doesn't have is still sent ([764729c](https://github.com/Hamlet-apps/Post-Office/commit/764729c9c031d643d8e0ff378c31c2fdeeb8fb90))
* **api:** an app that connects again takes back the app lists it left behind ([6ea9110](https://github.com/Hamlet-apps/Post-Office/commit/6ea9110ff6d70ad38bdc09a167d39b42cf5434d3))
* **i18n:** the last bits of the preferences and signup pages in Ukrainian and French ([323f783](https://github.com/Hamlet-apps/Post-Office/commit/323f783acc85cc147225cbe16ca82864e5776283))
* **settings:** connecting a building works when both apps run on the same host ([6f91b2a](https://github.com/Hamlet-apps/Post-Office/commit/6f91b2aceab75563fe8a84227f8331ba1fb4bf94))

## 0.1.0 (2026-12-14)

The first version: campaigns written by staff, app messages sent by connected buildings, and delivery by email,
Telegram and push, in each reader's language.
