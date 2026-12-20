"""Ukrainian and French for the wording readers see.

This covers the built-in wording the spec says must ship translated: email
footers, the signup form, the confirmation email, the preferences page and the
bot's own replies. The staff screens are not translated yet.

To apply after `manage.py makemessages -l uk -l fr --no-location`:

    pip install polib
    python locale/reader_wording.py
    python manage.py compilemessages --ignore=.venv
"""
from pathlib import Path

WORDING = {
    # msgid: (Ukrainian, French)
    # --- email footers
    "Unsubscribe": ("Відписатися", "Se désabonner"),
    "Manage preferences": ("Керувати налаштуваннями", "Gérer mes préférences"),
    "Get this on Telegram": ("Отримувати це в Telegram", "Recevoir ceci sur Telegram"),
    "You are getting this because you signed up for %(list)s.":
        ("Ви отримали цей лист, бо підписалися на «%(list)s».", "Vous recevez ce message parce que vous êtes inscrit à « %(list)s »."),
    "You are getting this because you signed up for news from us.":
        ("Ви отримали цей лист, бо підписалися на наші новини.", "Vous recevez ce message parce que vous êtes inscrit à nos nouvelles."),
    "You are getting this because of something you did with us, such as an order or a shift.":
        ("Ви отримали цей лист через вашу дію в нас, наприклад замовлення чи зміну.",
         "Vous recevez ce message à la suite d’une action de votre part, comme une commande ou un quart."),
    # --- signup form
    "Stay in the loop": ("Будьте в курсі", "Restez informé"),
    "Subscribe": ("Підписатися", "S’abonner"),
    "News and events from %(org)s, in your language.":
        ("Новини та події від %(org)s вашою мовою.", "Les nouvelles et événements de %(org)s, dans votre langue."),
    "First name": ("Ім’я", "Prénom"),
    "Email": ("Електронна пошта", "Courriel"),
    "What would you like to hear about?": ("Про що ви хочете отримувати повідомлення?", "De quoi souhaitez-vous entendre parler ?"),
    "Also send me updates on Telegram": ("Також надсилайте мені повідомлення в Telegram", "Envoyez-moi aussi les nouvelles sur Telegram"),
    "I agree to receive these messages. I can unsubscribe at any time.":
        ("Я погоджуюся отримувати ці повідомлення. Я можу відписатися будь-коли.",
         "J’accepte de recevoir ces messages. Je peux me désabonner en tout temps."),
    "By pressing Subscribe, I agree to receive these messages. I can unsubscribe at any time.":
        ("Натискаючи «Підписатися», я погоджуюся отримувати ці повідомлення. Я можу відписатися будь-коли.",
         "En appuyant sur S’abonner, j’accepte de recevoir ces messages. Je peux me désabonner en tout temps."),
    "Signing up is not open right now. Please come back later.":
        ("Підписка зараз недоступна. Будь ласка, зайдіть пізніше.", "L’inscription n’est pas ouverte pour le moment. Revenez plus tard."),
    "Enter your email address, like name@example.com.":
        ("Введіть вашу електронну адресу, наприклад name@example.com.", "Entrez votre adresse courriel, par exemple nom@example.com."),
    "Tick at least one thing you would like to hear about.":
        ("Позначте хоча б одну тему, яка вас цікавить.", "Cochez au moins un sujet qui vous intéresse."),
    "Tick the box to say you agree to receive these messages.":
        ("Поставте позначку, щоб підтвердити згоду отримувати ці повідомлення.",
         "Cochez la case pour confirmer que vous acceptez de recevoir ces messages."),
    "Too many signups came from your connection. Please try again in an hour.":
        ("З вашого з’єднання надійшло забагато заявок. Спробуйте ще раз за годину.",
         "Trop d’inscriptions proviennent de votre connexion. Réessayez dans une heure."),
    # --- thank-you and confirmation pages
    "Thank you, %(name)s": ("Дякуємо, %(name)s", "Merci, %(name)s"),
    "Thank you": ("Дякуємо", "Merci"),
    "Check your inbox. We sent you an email with one last step.":
        ("Перевірте пошту. Ми надіслали вам лист з останнім кроком.", "Vérifiez votre boîte de réception. Nous vous avons envoyé un courriel avec une dernière étape."),
    "Nothing after a few minutes? Look in your spam folder, or fill in the form again.":
        ("Нічого не прийшло за кілька хвилин? Перевірте папку «Спам» або заповніть форму ще раз.",
         "Rien après quelques minutes ? Regardez dans vos pourriels ou remplissez le formulaire de nouveau."),
    "You are signed up.": ("Ви підписані.", "Vous êtes inscrit."),
    "You are already signed up": ("Ви вже підписані", "Vous êtes déjà inscrit"),
    "This email address already gets everything you picked, so nothing was changed.":
        ("Ця електронна адреса вже отримує все, що ви обрали, тож нічого не змінилося.",
         "Cette adresse courriel reçoit déjà tout ce que vous avez choisi, donc rien n’a changé."),
    "We still sent you an email with a link to your choices, in case you want to change them. Nothing after a few minutes? Look in your spam folder.":
        ("Ми все одно надіслали вам лист із посиланням на ваші налаштування, якщо ви захочете їх змінити. Нічого не прийшло за кілька хвилин? Перевірте папку «Спам».",
         "Nous vous avons tout de même envoyé un courriel avec un lien vers vos choix, au cas où vous voudriez les modifier. Rien après quelques minutes ? Regardez dans vos pourriels."),
    "One more step for Telegram": ("Ще один крок для Telegram", "Encore une étape pour Telegram"),
    "Open our bot in Telegram and press Start. That connects it to you.":
        ("Відкрийте нашого бота в Telegram і натисніть Start. Так він під’єднається до вас.",
         "Ouvrez notre robot dans Telegram et appuyez sur Start. Il sera alors relié à vous."),
    "Open Telegram": ("Відкрити Telegram", "Ouvrir Telegram"),
    "You are confirmed": ("Підтверджено", "C’est confirmé"),
    "Your email address is confirmed.": ("Вашу електронну адресу підтверджено.", "Votre adresse courriel est confirmée."),
    "You will hear from us about:": ("Ви отримуватимете від нас:", "Vous recevrez de nos nouvelles sur :"),
    "This link no longer works": ("Це посилання більше не працює", "Ce lien ne fonctionne plus"),
    "It may be too old, or part of it went missing when it was copied. Use the link in a newer message from us, or sign up again.":
        ("Можливо, воно застаріле або скопіювалося не повністю. Скористайтеся посиланням із новішого повідомлення від нас або підпишіться знову.",
         "Il est peut-être trop ancien, ou une partie a été perdue en le copiant. Utilisez le lien d’un message plus récent ou inscrivez-vous de nouveau."),
    "Go to the signup form": ("Перейти до форми підписки", "Aller au formulaire d’inscription"),
    # --- confirmation and preferences emails
    "Please confirm your email address": ("Підтвердьте, будь ласка, вашу електронну адресу", "Veuillez confirmer votre adresse courriel"),
    "Hi %(name)s,": ("Вітаємо, %(name)s,", "Bonjour %(name)s,"),
    "Hi,": ("Вітаємо,", "Bonjour,"),
    "You asked to hear from %(org)s about: %(lists)s. Press the button to confirm this is your email address.":
        ("Ви попросили отримувати від %(org)s: %(lists)s. Натисніть кнопку, щоб підтвердити, що це ваша електронна адреса.",
         "Vous avez demandé à recevoir de %(org)s : %(lists)s. Appuyez sur le bouton pour confirmer qu’il s’agit bien de votre adresse courriel."),
    "If this was not you, ignore this email and you will hear nothing more.":
        ("Якщо це були не ви, проігноруйте цей лист, і більше нічого не надійде.",
         "Si ce n’était pas vous, ignorez ce courriel et vous ne recevrez rien d’autre."),
    "Confirm my email address": ("Підтвердити мою адресу", "Confirmer mon adresse courriel"),
    "Your choices at %(org)s": ("Ваші налаштування в %(org)s", "Vos choix chez %(org)s"),
    "Someone, probably you, just filled in our signup form with this email address. You are already with us, so nothing was changed. Press the button to see and change what you hear about.":
        ("Хтось, імовірно ви, щойно заповнив нашу форму підписки з цією адресою. Ви вже з нами, тож нічого не змінилося. Натисніть кнопку, щоб переглянути й змінити, що ви отримуєте.",
         "Quelqu’un, probablement vous, vient de remplir notre formulaire d’inscription avec cette adresse. Vous êtes déjà inscrit, donc rien n’a changé. Appuyez sur le bouton pour voir et modifier ce que vous recevez."),
    "If this was not you, there is nothing you need to do.":
        ("Якщо це були не ви, нічого робити не потрібно.", "Si ce n’était pas vous, vous n’avez rien à faire."),
    "Choose what I hear about": ("Обрати, що я отримую", "Choisir ce que je reçois"),
    "To get our messages on Telegram too, open this email where you use Telegram and press Connect Telegram.":
        ("Щоб отримувати наші повідомлення ще й у Telegram, відкрийте цей лист там, де користуєтеся Telegram, і натисніть «Під’єднати Telegram».",
         "Pour recevoir aussi nos messages sur Telegram, ouvrez ce courriel là où vous utilisez Telegram et appuyez sur « Relier Telegram »."),
    # --- preferences page
    "Choose what you hear about": ("Оберіть, що ви отримуєте", "Choisissez ce que vous recevez"),
    "%(name)s, choose what you hear about": ("%(name)s, оберіть, що ви отримуєте", "%(name)s, choisissez ce que vous recevez"),
    "Tick how you want to get each kind of message. Changes save as you go.":
        ("Позначте, як ви хочете отримувати кожен вид повідомлень. Зміни зберігаються одразу.",
         "Cochez la façon dont vous voulez recevoir chaque type de message. Les changements s’enregistrent au fur et à mesure."),
    "News": ("Новини", "Nouvelles"),
    "About things you signed up for": ("Про те, на що ви записалися", "À propos de ce à quoi vous vous êtes inscrit"),
    "You get each message everywhere you ticked. Push goes to the devices where you turned notifications on in that app, and you pick those devices there; unticking Push here stops it on all of them.":
        ("Ви отримуєте кожне повідомлення всюди, де стоїть позначка. Сповіщення надходять на пристрої, де ви ввімкнули їх у відповідному застосунку, і ці пристрої ви вибираєте там; якщо зняти позначку «Push» тут, вони зупиняться на всіх пристроях.",
         "Vous recevez chaque message partout où vous avez coché. Les notifications arrivent sur les appareils où vous les avez activées dans l’application, et vous choisissez ces appareils là-bas ; décocher Notifications ici les arrête sur tous vos appareils."),
    "Unsubscribe from all news": ("Відписатися від усіх новин", "Se désabonner de toutes les nouvelles"),
    "Done": ("Готово", "Terminé"),
    "You are unsubscribed from all news. You can tick anything back on whenever you like.":
        ("Ви відписалися від усіх новин. Ви можете будь-коли знову поставити позначки.",
         "Vous êtes désabonné de toutes les nouvelles. Vous pouvez recocher ce que vous voulez à tout moment."),
    "You will no longer get %(lists)s by email. Anything else you get is listed below.":
        ("Ви більше не отримуватимете «%(lists)s» електронною поштою. Усе інше, що ви отримуєте, показано нижче.",
         "Vous ne recevrez plus « %(lists)s » par courriel. Tout ce que vous recevez encore figure ci-dessous."),
    "Telegram is not connected yet, so nothing can arrive there. Open our bot and press Start.":
        ("Telegram ще не під’єднано, тому туди нічого не надійде. Відкрийте нашого бота й натисніть Start.",
         "Telegram n’est pas encore relié, donc rien ne peut y arriver. Ouvrez notre robot et appuyez sur Start."),
    "Connect Telegram": ("Під’єднати Telegram", "Relier Telegram"),
    "Your choices are saved": ("Ваші налаштування збережено", "Vos choix sont enregistrés"),
    "You can close this page. The link at the bottom of any message from us brings you back.":
        ("Можете закрити цю сторінку. Посилання внизу будь-якого нашого повідомлення поверне вас сюди.",
         "Vous pouvez fermer cette page. Le lien au bas de chacun de nos messages vous y ramènera."),
    "Change something else": ("Змінити ще щось", "Modifier autre chose"),
    "waiting for you to confirm": ("очікує вашого підтвердження", "en attente de votre confirmation"),
    "Waiting for you to confirm. Press to switch it on now.":
        ("Очікує вашого підтвердження. Натисніть, щоб увімкнути зараз.", "En attente de votre confirmation. Appuyez pour l’activer maintenant."),
    "not available": ("недоступно", "non disponible"),
    "%(list)s by email": ("«%(list)s» електронною поштою", "%(list)s par courriel"),
    "%(list)s by Telegram": ("«%(list)s» у Telegram", "%(list)s par Telegram"),
    "%(list)s by push": ("«%(list)s» push-сповіщенням", "%(list)s par notification"),
    "Sent with Post Office": ("Надіслано через Post Office", "Envoyé avec Post Office"),
    "Push": ("Push", "Notifications"),
    "Language": ("Мова", "Langue"),
    "Telegram": ("Telegram", "Telegram"),
    "on": ("увімкнено", "activé"),
    "off": ("вимкнено", "désactivé"),
    "This is a preview. Nothing can be sent from here.":
        ("Це попередній перегляд. Звідси нічого не надсилається.", "Ceci est un aperçu. Rien ne peut être envoyé d’ici."),
    # --- the bot's own replies
    "Connect this chat to your subscription": ("Під’єднати цей чат до вашої підписки", "Relier cette conversation à votre abonnement"),
    "Disconnect this chat": ("Від’єднати цей чат", "Délier cette conversation"),
    "See what I can do": ("Подивитися, що я вмію", "Voir ce que je sais faire"),
    "Sorry, I do not know that one. Type /help to see what I can do.":
        ("Вибачте, я не знаю такої команди. Надішліть /help, щоб побачити, що я вмію.",
         "Désolé, je ne connais pas cette commande. Tapez /help pour voir ce que je sais faire."),
    "Sorry, that is not working right now. Please try again later.":
        ("Вибачте, зараз це не працює. Спробуйте, будь ласка, пізніше.", "Désolé, cela ne fonctionne pas pour le moment. Réessayez plus tard."),
    "This link has already been used or is too old. Open your preferences page to get a new one, or sign up here: %(url)s":
        ("Це посилання вже використано або воно застаріле. Відкрийте сторінку налаштувань, щоб отримати нове, або підпишіться тут: %(url)s",
         "Ce lien a déjà été utilisé ou est trop ancien. Ouvrez votre page de préférences pour en obtenir un nouveau, ou inscrivez-vous ici : %(url)s"),
    "You are connected, %(name)s.": ("Вас під’єднано, %(name)s.", "Vous êtes relié, %(name)s."),
    "You are connected.": ("Вас під’єднано.", "Vous êtes relié."),
    "Messages you signed up for will arrive here. Choose what you get: %(url)s":
        ("Повідомлення, на які ви підписалися, надходитимуть сюди. Оберіть, що отримувати: %(url)s",
         "Les messages auxquels vous êtes inscrit arriveront ici. Choisissez ce que vous recevez : %(url)s"),
    "You are already connected. Choose what you get here: %(url)s":
        ("Вас уже під’єднано. Оберіть, що отримувати, тут: %(url)s", "Vous êtes déjà relié. Choisissez ce que vous recevez ici : %(url)s"),
    "Choose what you get and where: %(url)s":
        ("Оберіть, що й де отримувати: %(url)s", "Choisissez ce que vous recevez et où : %(url)s"),
    "To keep your account safe, we sent the link that connects Telegram to your email address. Open the email from us and press Connect Telegram.":
        ("Щоб захистити ваш обліковий запис, ми надіслали посилання для під’єднання Telegram на вашу електронну пошту. Відкрийте наш лист і натисніть «Під’єднати Telegram».",
         "Pour protéger votre compte, nous avons envoyé le lien qui relie Telegram à votre adresse courriel. Ouvrez notre courriel et appuyez sur « Relier Telegram »."),
    "Have you already signed up for messages from %(org)s?":
        ("Ви вже підписалися на повідомлення від %(org)s?", "Êtes-vous déjà inscrit aux messages de %(org)s ?"),
    "Have you already signed up for our messages?":
        ("Ви вже підписалися на наші повідомлення?", "Êtes-vous déjà inscrit à nos messages ?"),
    "Yes, I have": ("Так, уже", "Oui, c’est fait"),
    "No, not yet": ("Ні, ще ні", "Non, pas encore"),
    "Sign up here, and tick Telegram on the form: %(url)s":
        ("Підпишіться тут і позначте Telegram у формі: %(url)s", "Inscrivez-vous ici et cochez Telegram sur le formulaire : %(url)s"),
    "Send me the email address you signed up with, and I will email you a link that connects this chat.":
        ("Надішліть мені адресу електронної пошти, з якою ви підписалися, і я надішлю на неї посилання, що під’єднає цей чат.",
         "Envoyez-moi l’adresse courriel avec laquelle vous vous êtes inscrit, et je vous enverrai un lien qui relie cette conversation."),
    "That does not look like an email address. Send it like name@example.com, or press /start to begin again.":
        ("Це не схоже на адресу електронної пошти. Надішліть її у вигляді name@example.com або натисніть /start, щоб почати знову.",
         "Cela ne ressemble pas à une adresse courriel. Envoyez-la sous la forme nom@exemple.com, ou appuyez sur /start pour recommencer."),
    "I have sent a few emails from this chat already. Please check your inbox, or try again in an hour.":
        ("Із цього чату вже надіслано кілька листів. Перевірте пошту або спробуйте знову за годину.",
         "J’ai déjà envoyé quelques courriels depuis cette conversation. Vérifiez votre boîte de réception, ou réessayez dans une heure."),
    "If %(address)s is signed up with us, a link that connects this chat is on its way there. Open it where you use Telegram. Nothing arriving? You may not be signed up yet: %(url)s":
        ("Якщо %(address)s підписано в нас, посилання для під’єднання цього чату вже надходить туди. Відкрийте його там, де користуєтеся Telegram. Нічого не надійшло? Можливо, ви ще не підписалися: %(url)s",
         "Si %(address)s est inscrit chez nous, un lien qui relie cette conversation y est en route. Ouvrez-le là où vous utilisez Telegram. Rien reçu ? Vous n’êtes peut-être pas encore inscrit : %(url)s"),
    "Done. This chat is disconnected and nothing more will arrive here. To connect it again, press /start.":
        ("Готово. Цей чат від’єднано, і сюди більше нічого не надходитиме. Щоб під’єднати його знову, натисніть /start.",
         "C’est fait. Cette conversation est déliée et plus rien n’arrivera ici. Pour la relier de nouveau, appuyez sur /start."),
    "This chat is not connected yet. Press /start to connect it.":
        ("Цей чат ще не під’єднано. Натисніть /start, щоб під’єднати його.", "Cette conversation n’est pas encore reliée. Appuyez sur /start pour la relier."),
    "Connect Telegram to %(org)s": ("Під’єднайте Telegram до %(org)s", "Reliez Telegram à %(org)s"),
    "Someone, probably you, asked our Telegram bot to send messages to the chat they wrote from. Open this email where you use Telegram and press the button to connect it.":
        ("Хтось, імовірно ви, попросив нашого бота в Telegram надсилати повідомлення в чат, з якого писав. Відкрийте цей лист там, де користуєтеся Telegram, і натисніть кнопку, щоб під’єднати його.",
         "Quelqu’un, probablement vous, a demandé à notre robot Telegram d’envoyer des messages dans la conversation d’où il écrivait. Ouvrez ce courriel là où vous utilisez Telegram et appuyez sur le bouton pour la relier."),
    "If this was not you, ignore this email and nothing will be connected.":
        ("Якщо це були не ви, проігноруйте цей лист, і нічого не буде під’єднано.", "Si ce n’était pas vous, ignorez ce courriel et rien ne sera relié."),
    "What you get, your language, or disconnect":
        ("Що отримувати, мова або від’єднання", "Ce que vous recevez, votre langue, ou délier"),
    "What would you like to change?": ("Що ви хочете змінити?", "Que souhaitez-vous changer ?"),
    "Choose what I get": ("Обрати, що отримувати", "Choisir ce que je reçois"),
    "Change language": ("Змінити мову", "Changer de langue"),
    "Back": ("Назад", "Retour"),
    "Disconnect this chat? Nothing more will arrive here until you connect it again.":
        ("Від’єднати цей чат? Сюди нічого не надходитиме, доки ви не під’єднаєте його знову.",
         "Délier cette conversation ? Plus rien n’arrivera ici tant que vous ne la relierez pas."),
    "Yes, disconnect": ("Так, від’єднати", "Oui, délier"),
    "Which language would you like?": ("Якою мовою вам писати?", "Quelle langue préférez-vous ?"),
    "Here is what I can do:": ("Ось що я вмію:", "Voici ce que je sais faire :"),
    "That is a lot of commands. Please wait a minute and try again.":
        ("Забагато команд. Зачекайте хвилину й спробуйте знову.", "Cela fait beaucoup de commandes. Attendez une minute et réessayez."),
    "This one is for people who are connected. Press /start to connect, then try again.":
        ("Ця команда для під’єднаних людей. Натисніть /start, щоб під’єднатися, і спробуйте знову.",
         "Cette commande est réservée aux personnes reliées. Appuyez sur /start pour vous relier, puis réessayez."),
    "Saved. I will write to you in English.": ("Збережено. Я писатиму вам українською.", "C’est noté. Je vous écrirai en français."),
}


def main():
    import polib

    root = Path(__file__).resolve().parent
    for index, code in enumerate(("uk", "fr")):
        path = root / code / "LC_MESSAGES" / "django.po"
        po = polib.pofile(str(path))
        ids = {e.msgid: e for e in po}
        done, missing = 0, []
        for msgid, pair in WORDING.items():
            entry = ids.get(msgid)
            if entry is None:
                missing.append(msgid)
                continue
            entry.msgstr = pair[index]
            if "fuzzy" in entry.flags:
                entry.flags.remove("fuzzy")
            done += 1
        po.save()
        print(f"{code}: {done} translated, {len(missing)} not found in the catalogue")
        for msgid in missing:
            print("   missing:", msgid[:70])


if __name__ == "__main__":
    main()
