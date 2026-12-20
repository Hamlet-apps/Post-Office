# Changelog

Release Please adds each new release at the top of this file, from the `feat:` and `fix:` commits since the last one.

## [0.6.0](https://github.com/Hamlet-apps/Post-Office/compare/v0.5.2...v0.6.0) (2026-12-20)


### Features

* **people:** signup links can say who the signup is attributed to, and Switchboard hears when someone new signs up ([835fa8c](https://github.com/Hamlet-apps/Post-Office/commit/835fa8cf100acba71d9e538452f14ef0b566ec0f))
* **people:** signup links can say who the signup is attributed to, and Switchboard hears when someone new signs up ([c3ad256](https://github.com/Hamlet-apps/Post-Office/commit/c3ad25642c1212532cdbbd6e327d44193939e763))


### Bug Fixes

* **campaigns:** say the app sender is for app messages only when no newsletter sender exists ([938be39](https://github.com/Hamlet-apps/Post-Office/commit/938be39f4f4684225b99df4f1e386c96959ec17d))
* **campaigns:** say the app sender is for app messages only when no newsletter sender exists ([7eaf46b](https://github.com/Hamlet-apps/Post-Office/commit/7eaf46bb41dfb9a3c2b479e40e46e48f07460c68))
* **locale:** remove duplicate "Add a newsletter sender" entry that broke compilemessages ([2f01307](https://github.com/Hamlet-apps/Post-Office/commit/2f01307f83707f1c3c923940315102314be3edd3))
* **locale:** remove duplicate "Add a newsletter sender" entry that broke compilemessages ([bc9ab6b](https://github.com/Hamlet-apps/Post-Office/commit/bc9ab6bee294e006d1a6b15a2f16de428d614b09))
* **signup:** tell someone who is already signed up, and send the confirmation again to someone who never confirmed ([e9588c7](https://github.com/Hamlet-apps/Post-Office/commit/e9588c775996a217d7d256fc1c6367b05bf0112a))
* **signup:** tell someone who is already signed up, and send the confirmation again to someone who never confirmed ([50331c2](https://github.com/Hamlet-apps/Post-Office/commit/50331c224fb115ba2336607efc5a142dc5d038a7))

## [0.5.2](https://github.com/Hamlet-apps/Post-Office/compare/v0.5.1...v0.5.2) (2026-12-18)


### Bug Fixes

* **dashboard:** engagement charts no longer stretch and blur after switching between 7, 30 and 90 days ([84b3147](https://github.com/Hamlet-apps/Post-Office/commit/84b3147bf358b931ba844f5290e79e7431f55c5e))
* **dashboard:** engagement charts no longer stretch and blur after switching between 7, 30 and 90 days ([b1d2aaf](https://github.com/Hamlet-apps/Post-Office/commit/b1d2aafe9250408385f8ec7af371d7f0d7fd7455))

## [0.5.1](https://github.com/Hamlet-apps/Post-Office/compare/v0.5.0...v0.5.1) (2026-12-18)


### Bug Fixes

* **shell:** the side rail now looks like Pavilion's and Town Hall's ([e51219a](https://github.com/Hamlet-apps/Post-Office/commit/e51219a4180d871b6aaad5afda9bbbf6fc145588))
* **shell:** the side rail now looks like Pavilion's and Town Hall's ([7c3ecbe](https://github.com/Hamlet-apps/Post-Office/commit/7c3ecbedbba531e8cc9ac09abf94958a9bf015f8))

## [0.5.0](https://github.com/Hamlet-apps/Post-Office/compare/v0.4.0...v0.5.0) (2026-12-17)


### Features

* **commands:** pass a Telegram command to a Switchboard workflow, which can reply, show buttons and ask questions in the chat ([36d0ef1](https://github.com/Hamlet-apps/Post-Office/commit/36d0ef1beba963681a9583984b99daf2dd2f1a93))
* **switchboard:** connect Post Office to Switchboard and pass Telegram commands to its workflows ([09580e8](https://github.com/Hamlet-apps/Post-Office/commit/09580e855dc0d257938b818a2d0b9d072fa60b55))
* **switchboard:** connect Post Office to Switchboard, so workflows can send messages and hear what happens here ([f6e463b](https://github.com/Hamlet-apps/Post-Office/commit/f6e463b1706ab39ce158729c479da86572d2b086))
* **telegram:** TELEGRAM_API_URL points the bot at a stand-in for Telegram, for trying things out without a real bot ([3eeedd5](https://github.com/Hamlet-apps/Post-Office/commit/3eeedd5e8db5934a2068ecf4ad427cd59b33b9db))

## [0.4.0](https://github.com/Hamlet-apps/Post-Office/compare/v0.3.0...v0.4.0) (2026-12-17)


### Features

* **commands:** /preferences is a button menu, and the bot's menu is down to /start, /preferences and /help ([ab0570c](https://github.com/Hamlet-apps/Post-Office/commit/ab0570c2ffb99a3a98f714827393b0be0e83a080))
* **commands:** /start asks whether they signed up and emails existing subscribers their connect link ([63e6c02](https://github.com/Hamlet-apps/Post-Office/commit/63e6c028cd53e0508392a9b289b7e5efe91d16f7))
* **commands:** /stop disconnects the chat, /preferences sends the preferences link, and a new bot gets its menu ([2ac2aaa](https://github.com/Hamlet-apps/Post-Office/commit/2ac2aaa76cff85593359e8424aa9c9a2dc792fe2))
* **commands:** a command's handler can send messages with buttons and hear which one was pressed ([2ed8606](https://github.com/Hamlet-apps/Post-Office/commit/2ed86069debb7ea567a58ead425012f0c94bc684))
* **commands:** the settings menu is /settings, Telegram's usual name for it ([22b401d](https://github.com/Hamlet-apps/Post-Office/commit/22b401d51c961a84fe7e7b363eb38dd6adc158cf))


### Bug Fixes

* **channels:** emails get through when port 587 is blocked, and retries run without Redis ([d4517d2](https://github.com/Hamlet-apps/Post-Office/commit/d4517d2834d231828140063c27b0fc4904600392))
* **commands:** a command's address can answer with plain text, HTML or any JSON ([a914d74](https://github.com/Hamlet-apps/Post-Office/commit/a914d744569eecbec0a8f75e4bb61c2bc0e89e06))
* **commands:** links in the bot's replies can be tapped, on localhost too ([ed486be](https://github.com/Hamlet-apps/Post-Office/commit/ed486be9f792d176867a803dcedc1866259c1b64))
* **commands:** the bot's menu shows up even when BotFather set one for private chats ([0fa0cf6](https://github.com/Hamlet-apps/Post-Office/commit/0fa0cf6033d4cf4e260b65694c61e8cbd8146ad4))
* **commands:** the language confirmation reads naturally in Ukrainian and French ([086dc5c](https://github.com/Hamlet-apps/Post-Office/commit/086dc5c8295283dc1879f1b0dace87ae057f5e1e))
* **core:** without Redis, the bot answers right after a restart ([48550ff](https://github.com/Hamlet-apps/Post-Office/commit/48550ff2c5eb55abf87712e2a2b66f844df05b8e))
* **docker:** the image leaves out the virtualenv and the web container stops cleanly ([bd305b6](https://github.com/Hamlet-apps/Post-Office/commit/bd305b68158f1a3a21b6ee2879c796cefc5769e3))
* **docker:** the web app no longer takes a port on the server ([0d42d70](https://github.com/Hamlet-apps/Post-Office/commit/0d42d7089e281437c7f2beb62700206a8bbae213))
* **public:** someone already signed up can connect Telegram from the signup form ([905b62d](https://github.com/Hamlet-apps/Post-Office/commit/905b62d50887f4916586826fb44144dc1be3cfd2))
* **settings:** an https Post Office refuses to start without its keys and is https-only ([36e8665](https://github.com/Hamlet-apps/Post-Office/commit/36e86656d2681263ba6c746e7f889558f5c4c22b))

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
