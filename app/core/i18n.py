from __future__ import annotations

from app.core.user_preferences import Language, normalize_language

MENU_KEYS: dict[str, dict[Language, str]] = {
    "deadlines": {"kk": "Мерзімдер", "ru": "Сроки сдачи", "en": "Deadlines"},
    "courses": {"kk": "Пәндер", "ru": "Предметы", "en": "Courses"},
    "grades": {"kk": "Соңғы бағалар", "ru": "Последние оценки", "en": "Recent grades"},
    "scholarship": {"kk": "Шәкіртақы", "ru": "Стипендия", "en": "Scholarship"},
    "check": {"kk": "Moodle тексеру", "ru": "Проверить Moodle", "en": "Check Moodle"},
    "status": {"kk": "Күйі", "ru": "Состояние", "en": "Status"},
    "profile": {"kk": "Профиль", "ru": "Профиль", "en": "Profile"},
    "settings": {"kk": "Баптаулар", "ru": "Настройки", "en": "Settings"},
    "help": {"kk": "Көмек", "ru": "Помощь", "en": "Help"},
    "connect": {"kk": "Moodle қосу", "ru": "Подключить Moodle", "en": "Connect Moodle"},
    "connect_device": {
        "kk": "Кеңейтімді қосу",
        "ru": "Подключить расширение",
        "en": "Connect extension",
    },
    "disconnect": {"kk": "Moodle өшіру", "ru": "Отключить Moodle", "en": "Disconnect Moodle"},
}


def menu_label(key: str, lang: str | None = "ru") -> str:
    return MENU_KEYS[key][normalize_language(lang)]


def menu_variants(key: str) -> tuple[str, ...]:
    return tuple(MENU_KEYS[key].values())


_STRINGS: dict[str, dict[Language, str]] = {
    "btn_open_moodle": {
        "kk": "Moodle ашу",
        "ru": "Открыть Moodle",
        "en": "Open Moodle",
    },
    "btn_refresh_session": {
        "kk": "Сессияны жаңарту",
        "ru": "Обновить сессию",
        "en": "Refresh session",
    },
    "btn_check_again": {
        "kk": "Қайта тексеру",
        "ru": "Проверить снова",
        "en": "Check again",
    },
    "btn_connect_extension": {
        "kk": "Кеңейтімді қосу",
        "ru": "Подключить расширение",
        "en": "Connect extension",
    },
    "btn_get_extension_code": {
        "kk": "Кеңейтім кодын алу",
        "ru": "Получить код для расширения",
        "en": "Get extension code",
    },
    "btn_cancel": {
        "kk": "Болдырмау",
        "ru": "Отмена",
        "en": "Cancel",
    },
    "btn_back": {
        "kk": "‹ Артқа",
        "ru": "‹ Назад",
        "en": "‹ Back",
    },
    "btn_back_to_list": {
        "kk": "‹ Тізімге",
        "ru": "‹ К списку",
        "en": "‹ Back to list",
    },
    "btn_reload": {
        "kk": "↻ Жаңарту",
        "ru": "↻ Обновить",
        "en": "↻ Refresh",
    },
    "choose_action": {
        "kk": "Әрекетті таңдаңыз",
        "ru": "Выберите действие",
        "en": "Choose an action",
    },
    "use_private_chat": {
        "kk": "Ботты жеке чатта пайдаланыңыз.",
        "ru": "Используйте бота в личном чате.",
        "en": "Use the bot in a private chat.",
    },
    "open_private_chat": {
        "kk": "Ботты жеке чатта ашыңыз.",
        "ru": "Откройте бота в личном чате.",
        "en": "Open the bot in a private chat.",
    },
    "personal_not_configured": {
        "kk": "Жеке Moodle аккаунттары әкімші тарапынан әлі бапталмаған.",
        "ru": "Личные Moodle-аккаунты пока не настроены администратором бота.",
        "en": "Personal Moodle accounts are not configured yet by the bot administrator.",
    },
    "personal_not_configured_short": {
        "kk": "Жеке аккаунттар бапталмаған.",
        "ru": "Личные аккаунты не настроены.",
        "en": "Personal accounts are not configured.",
    },
    "moodle_not_connected": {
        "kk": "Moodle әлі қосылмаған. «Moodle қосу» батырмасын басыңыз.",
        "ru": "Moodle ещё не подключён. Нажмите «Подключить Moodle».",
        "en": "Moodle is not connected yet. Tap \"Connect Moodle\".",
    },
    "connect_first_short": {
        "kk": "Алдымен /connect арқылы Moodle қосыңыз.",
        "ru": "Сначала подключите Moodle через /connect.",
        "en": "Connect Moodle first using /connect.",
    },
    "session_decrypt_failed": {
        "kk": "Сақталған сессияны шешу мүмкін болмады. Cookie мәнін /connect арқылы қайта жіберіңіз.",
        "ru": "Не удалось расшифровать сохранённую сессию. Отправьте cookie повторно через /connect.",
        "en": "Could not decrypt the stored session. Please send the cookie again via /connect.",
    },
    "moodle_fetch_failed": {
        "kk": "Moodle деректерін алу мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "Не удалось получить данные Moodle. Попробуйте позже.",
        "en": "Could not fetch Moodle data. Please try again later.",
    },
    "moodle_fetch_failed_check": {
        "kk": "Moodle деректерін алу мүмкін болмады. Сессияны тексеріп, кейінірек қайталап көріңіз.",
        "ru": "Не удалось получить данные Moodle. Проверьте сессию и попробуйте позже.",
        "en": "Could not fetch Moodle data. Check your session and try again later.",
    },
    "session_expired_alert": {
        "kk": "Moodle сессиясының мерзімі аяқталды.",
        "ru": "Сессия Moodle истекла.",
        "en": "Your Moodle session has expired.",
    },
    "expired_title": {
        "kk": "<b>Moodle сессиясы аяқталды</b>",
        "ru": "⚠️ <b>Сессия в Moodle была завершена</b>",
        "en": "<b>Your Moodle session has ended</b>",
    },
    "expired_reason": {
        "kk": "Сіз Moodle сайтында «Шығу» басқан боларсыз немесе жүйе ескі токендерді өшірді.",
        "ru": "Возможно, вы нажали «Выход» на сайте Moodle или университет сбросил старые токены.",
        "en": "You may have signed out on Moodle or the university reset older session tokens.",
    },
    "expired_hint_paired": {
        "kk": (
            "Кеңейтімі бар браузерде <b>«Moodle ашу»</b> батырмасын басып кіріңіз — "
            "сессия автоматты түрде қалпына келеді.\n"
            "Немесе күйін тексеру не cookie-ді қолмен жіберу үшін <b>«Сессияны жаңарту»</b> батырмасын басыңыз."
        ),
        "ru": (
            "Нажмите <b>«Открыть Moodle»</b> ниже в браузере с расширением и войдите — "
            "сессия восстановится автоматически.\n"
            "Либо нажмите <b>«Обновить сессию»</b>, чтобы проверить статус или отправить cookie вручную."
        ),
        "en": (
            "Tap <b>Open Moodle</b> below in the browser with the extension and sign in — "
            "your session will recover automatically.\n"
            "Or tap <b>Refresh session</b> to check status or send a cookie manually."
        ),
    },
    "expired_hint_device_api": {
        "kk": (
            "Жаңартуларды қайта алу үшін <b>«Moodle ашу»</b> басып кіріңіз де, "
            "<b>«Сессияны жаңарту»</b> батырмасын таңдаңыз (немесе автожаңарту үшін кеңейтімді қосыңыз)."
        ),
        "ru": (
            "Чтобы снова получать обновления, нажмите <b>«Открыть Moodle»</b>, войдите в аккаунт "
            "и нажмите <b>«Обновить сессию»</b> (или подключите расширение для автообновления)."
        ),
        "en": (
            "To resume updates, tap <b>Open Moodle</b>, sign in, and tap "
            "<b>Refresh session</b> (or connect the browser extension for automatic updates)."
        ),
    },
    "expired_hint_manual": {
        "kk": (
            "Жаңартуларды қайта алу үшін <b>«Moodle ашу»</b> басып кіріңіз де, "
            "<b>«Сессияны жаңарту»</b> батырмасын басыңыз (немесе /connect жіберіңіз)."
        ),
        "ru": (
            "Чтобы снова получать обновления, нажмите <b>«Открыть Moodle»</b>, войдите в аккаунт "
            "и нажмите <b>«Обновить сессию»</b> (или отправьте /connect)."
        ),
        "en": (
            "To resume updates, tap <b>Open Moodle</b>, sign in, and tap "
            "<b>Refresh session</b> (or send /connect)."
        ),
    },
    "session_restored_auto": {
        "kk": (
            "<b>Moodle сессиясы автоматты түрде қалпына келтірілді</b>\n\n"
            "Кеңейтім жаңа сессияны жіберді — хабарландырулар қайта іске қосылды."
        ),
        "ru": (
            "<b>Сессия Moodle восстановлена автоматически</b>\n\n"
            "Расширение передало новую сессию — уведомления снова активны."
        ),
        "en": (
            "<b>Moodle session restored automatically</b>\n\n"
            "The extension sent a fresh session — notifications are active again."
        ),
    },
    "session_active_now": {
        "kk": (
            "<b>Moodle сессиясы белсенді</b>\n\n"
            "Қосылым жұмыс істеп тұр — тапсырмалар, мерзімдер және бағалар туралы хабарландырулар қосулы."
        ),
        "ru": (
            "<b>Сессия Moodle активна</b>\n\n"
            "Подключение работает — уведомления о заданиях, сроках и оценках включены."
        ),
        "en": (
            "<b>Moodle session is active</b>\n\n"
            "Your connection works — assignment, deadline, and grade notifications are enabled."
        ),
    },
    "session_active_toast": {
        "kk": "Сессия белсенді",
        "ru": "Сессия Moodle активна!",
        "en": "Session is active",
    },
    "refresh_transient_error": {
        "kk": (
            "<b>Тексеру үшін Moodle-мен байланысу мүмкін болмады</b>\n\n"
            "Сәл кейінірек <b>«Қайта тексеру»</b> батырмасын басыңыз немесе жаңа <code>MoodleSession</code> cookie-ді келесі хабарламамен жіберіңіз."
        ),
        "ru": (
            "<b>Не удалось связаться с Moodle для проверки</b>\n\n"
            "Попробуйте нажать <b>«Проверить снова»</b> чуть позже "
            "или отправьте новую cookie <code>MoodleSession</code> следующим сообщением."
        ),
        "en": (
            "<b>Could not reach Moodle to verify</b>\n\n"
            "Try tapping <b>Check again</b> shortly, or send a new "
            "<code>MoodleSession</code> cookie in your next message."
        ),
    },
    "refresh_paired_prompt": {
        "kk": (
            "<b>Moodle сессиясын жаңарту</b>\n\n"
            "Ағымдағы сессия әлі белсенді емес.\n\n"
            "<b>1-тәсіл (автоматты):</b> кеңейтімі бар браузерде <b>«Moodle ашу»</b> батырмасын басып кіріңіз — "
            "кеңейтім сессияны өзі жібереді, содан кейін <b>«Қайта тексеру»</b> батырмасын басыңыз.\n\n"
            "<b>2-тәсіл (қолмен):</b> <code>MoodleSession</code> мәнін көшіріп, "
            "<b>келесі хабарламамен жіберіңіз</b> (/connect командасынсыз)."
        ),
        "ru": (
            "<b>Обновление сессии Moodle</b>\n\n"
            "Текущая сессия ещё не активна.\n\n"
            "<b>Способ 1 (автоматически):</b> нажмите <b>«Открыть Moodle»</b> в браузере с расширением и войдите — "
            "расширение передаст сессию само, затем нажмите <b>«Проверить снова»</b>.\n\n"
            "<b>Способ 2 (вручную):</b> скопируйте <code>MoodleSession</code> и "
            "<b>просто отправьте её следующим сообщением</b> (без команды /connect)."
        ),
        "en": (
            "<b>Refresh Moodle session</b>\n\n"
            "The current session is not active yet.\n\n"
            "<b>Option 1 (automatic):</b> tap <b>Open Moodle</b> in the browser with the extension and sign in — "
            "the extension will sync the session, then tap <b>Check again</b>.\n\n"
            "<b>Option 2 (manual):</b> copy <code>MoodleSession</code> and "
            "<b>send it in your next message</b> (no /connect command needed)."
        ),
    },
    "refresh_manual_prompt": {
        "kk": (
            "<b>Moodle сессиясын жаңарту</b>\n\n"
            "1. <b>«Moodle ашу»</b> батырмасын басып аккаунтқа кіріңіз.\n"
            "2. <code>MoodleSession</code> мәнін көшіріңіз (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Оны келесі хабарламамен жіберіңіз</b> (/connect командасын жазу қажет емес)."
        ),
        "ru": (
            "<b>Обновление сессии Moodle</b>\n\n"
            "1. Нажмите <b>«Открыть Moodle»</b> и войдите в аккаунт.\n"
            "2. Скопируйте значение <code>MoodleSession</code> (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Отправьте его следующим сообщением</b> сюда (команду /connect вводить не нужно)."
        ),
        "en": (
            "<b>Refresh Moodle session</b>\n\n"
            "1. Tap <b>Open Moodle</b> and sign in to your account.\n"
            "2. Copy the <code>MoodleSession</code> value (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Send it in your next message</b> here (no /connect command needed)."
        ),
    },
    "refresh_manual_ext_hint": {
        "kk": "\n\nCookie-ді қолмен көшірмеу үшін <b>«Кеңейтімді қосу»</b> батырмасын басыңыз.",
        "ru": "\n\nЧтобы не копировать cookie вручную, нажмите <b>«Подключить расширение»</b>.",
        "en": "\n\nTo avoid copying cookies manually, tap <b>Connect extension</b>.",
    },
    "refresh_cancelled": {
        "kk": "Сессияны жаңарту тоқтатылды.",
        "ru": "Обновление сессии отменено.",
        "en": "Session refresh cancelled.",
    },
    "nothing_to_cancel": {
        "kk": "Болдырмайтын белсенді әрекет жоқ.",
        "ru": "Нет активного действия для отмены.",
        "en": "There is no active action to cancel.",
    },
    "awaited_slash_hint": {
        "kk": "<code>MoodleSession</code> cookie мәні күтілуде. Оны хабарламамен жіберіңіз немесе «Болдырмау» батырмасын басыңыз.",
        "ru": "Ожидается значение cookie <code>MoodleSession</code>. Отправьте его сообщением или нажмите «Отмена».",
        "en": "Waiting for the <code>MoodleSession</code> cookie value. Send it as a message or tap Cancel.",
    },
    "invalid_cookie_awaiting": {
        "kk": "<code>MoodleSession</code> пішімі дұрыс емес (бос орын мен тырнақша болмауы тиіс). Тек cookie мәнін жіберіңіз немесе «Болдырмау» басыңыз.",
        "ru": "Некорректный формат <code>MoodleSession</code> (в cookie не должно быть пробелов и кавычек). Отправьте только значение cookie или нажмите «Отмена».",
        "en": "Invalid <code>MoodleSession</code> format (spaces and quotes are not allowed). Send only the cookie value or tap Cancel.",
    },
    "language_updated_reply": {
        "kk": "Тіл жаңартылды: Қазақша.",
        "ru": "Язык обновлён: Русский.",
        "en": "Language updated: English.",
    },
    "start_connected": {
        "kk": "<b>Қош келдіңіз!</b>\n\nMoodle қосылған. Мұнда тапсырмаларды, мерзімдерді және бағаларды бақылай аласыз.\n\nТөмендегі мәзірден қажетті бөлімді таңдаңыз.",
        "ru": "👋 <b>Добро пожаловать!</b>\n\nMoodle подключён. Здесь можно следить за заданиями, сроками и оценками.\n\nВыберите нужный раздел в меню ниже.",
        "en": "<b>Welcome!</b>\n\nMoodle is connected. You can track assignments, deadlines, and grades here.\n\nChoose an action from the menu below.",
    },
    "start_unconnected": {
        "kk": (
            "<b>Сәлем! Мен Moodle-ді бақылауға көмектесемін</b>\n\n"
            "Тапсырмалар, мерзімдер және бағалар туралы хабарландыру алу үшін Moodle қосыңыз.\n\n"
            "<a href=\"{ext_url}\">Chrome кеңейтімін орнатыңыз</a>, браузерде Moodle-ге кіріп, "
            "мәзірдегі «Кеңейтімді қосу» батырмасын басыңыз.\n"
            "Немесе қолмен қосу үшін <code>/connect MoodleSession=сіздің_cookie</code> жіберіңіз."
        ),
        "ru": (
            "👋 <b>Привет! Я помогу следить за Moodle</b>\n\n"
            "Подключите Moodle, чтобы получать задания, сроки и оценки.\n\n"
            "<a href=\"{ext_url}\">Установить расширение для Chrome</a>, "
            "войдите в Moodle в этом браузере и нажмите «Подключить расширение» в меню.\n"
            "Можно подключиться вручную командой "
            "<code>/connect MoodleSession=ваша_cookie</code>."
        ),
        "en": (
            "<b>Hello! I can help you track Moodle</b>\n\n"
            "Connect Moodle to receive assignments, deadlines, and grade alerts.\n\n"
            "<a href=\"{ext_url}\">Install the Chrome extension</a>, sign in to Moodle in that browser, "
            "and tap \"Connect extension\" in the menu.\n"
            "Or connect manually with <code>/connect MoodleSession=your_cookie</code>."
        ),
    },
    "help_body": {
        "kk": (
            "<b>Бот бойынша нұсқаулық</b>\n\n"
            "<b>Мәзір батырмалары</b>\n"
            "• <b>Пәндер</b> — курстар тізімі, тапсырмалар және бағалар.\n"
            "• <b>Мерзімдер</b> — алдағы дедлайндар (<code>/deadlines all</code> тапсырылғандарын да көрсетеді).\n"
            "• <b>Соңғы бағалар</b> — соңғы нәтижелер (<code>/grades recent</code>).\n"
            "• <b>Шәкіртақы</b> — курстар бойынша немесе қолмен есептеу, мысалы <code>/scholarship 75 80</code>.\n"
            "• <b>Профиль</b> — аты-жөні, тобы және баркод.\n"
            "• <b>Moodle тексеру</b> — қазір жаңарту.\n"
            "• <b>Баптаулар</b> — тіл, хабарландырулар, дедлайн еске салғыштары, тыныш уақыт және қосылым.\n\n"
            "<b>Командалар</b>\n"
            "<code>/connect</code>, <code>/connect_device</code>, <code>/settings</code>, <code>/check</code>, "
            "<code>/courses</code>, <code>/grades</code>, <code>/deadlines</code>, <code>/scholarship</code>, "
            "<code>/profile</code>, <code>/status</code>, <code>/disconnect</code>."
        ),
        "ru": (
            "<b>Инструкция по боту</b>\n\n"
            "<b>Кнопки меню</b>\n"
            "• <b>Предметы</b> — список курсов. Выберите курс, чтобы открыть его задания и оценки.\n"
            "• <b>Сроки сдачи</b> — ближайшие дедлайны. Команда <code>/deadlines all</code> "
            "также показывает уже сданные работы.\n"
            "• <b>Последние оценки</b> — последние результаты. Команда "
            "<code>/grades recent</code> показывает их списком.\n"
            "• <b>Стипендия</b> — расчёт по оценкам курсов или вручную по Midterm и Endterm, "
            "например <code>/scholarship 75 80</code>.\n"
            "• <b>Профиль</b> — имя, фамилия, группа и баркод студента.\n"
            "• <b>Проверить Moodle</b> — запустить проверку сейчас.\n"
            "• <b>Настройки</b> — язык (қаз/рус/eng), фильтры уведомлений, дедлайны, курсы и тихие часы.\n\n"
            "<b>Команды</b>\n"
            "<code>/start</code>, <code>/help</code>, <code>/settings</code>, <code>/connect</code>, "
            "<code>/connect_device</code>, <code>/profile</code>, <code>/check</code>, <code>/courses</code>, "
            "<code>/grades</code>, <code>/deadlines</code>, <code>/status</code>, <code>/disconnect</code>."
        ),
        "en": (
            "<b>Bot guide</b>\n\n"
            "<b>Menu buttons</b>\n"
            "• <b>Courses</b> — list of courses. Pick a course to see its assignments and grades.\n"
            "• <b>Deadlines</b> — upcoming due dates. <code>/deadlines all</code> includes submitted work.\n"
            "• <b>Recent grades</b> — latest grades (<code>/grades recent</code>).\n"
            "• <b>Scholarship</b> — calculation by courses or manually, e.g. <code>/scholarship 75 80</code>.\n"
            "• <b>Profile</b> — student name, group, and barcode.\n"
            "• <b>Check Moodle</b> — fetch updates now.\n"
            "• <b>Settings</b> — language (kk/ru/en), notification filters, deadlines, quiet hours, and connection.\n\n"
            "<b>Commands</b>\n"
            "<code>/start</code>, <code>/help</code>, <code>/settings</code>, <code>/connect</code>, "
            "<code>/connect_device</code>, <code>/profile</code>, <code>/check</code>, <code>/courses</code>, "
            "<code>/grades</code>, <code>/deadlines</code>, <code>/status</code>, <code>/disconnect</code>."
        ),
    },
    "connect_instruction": {
        "kk": (
            "<b>Moodle қосу</b>\n\n"
            "1. <a href=\"{ext_url}\">Chrome Web Store-дан кеңейтімді орнатыңыз</a> "
            "және осы браузерде Moodle-ге кіріңіз.\n"
            "2. «Кеңейтімді қосу» батырмасын басып, берілген кодты кеңейтімге енгізіңіз.\n\n"
            "Кеңейтімсіз қолмен қосу:\n"
            "Moodle-ге кіріп, <code>MoodleSession</code> мәнін көшіріңіз (Application → Cookies), "
            "<b>«Сессияны жаңарту»</b> басыңыз немесе <code>/connect MoodleSession=мәні</code> жіберіңіз."
        ),
        "ru": (
            "<b>Подключение Moodle</b>\n\n"
            "1. <a href=\"{ext_url}\">Установите расширение из Chrome Web Store</a> "
            "и войдите в Moodle в этом браузере.\n"
            "2. Нажмите «Подключить расширение» в меню бота (или кнопку ниже) и введите код в расширении.\n\n"
            "Для ручного подключения без расширения:\n"
            "Войдите в Moodle, скопируйте <code>MoodleSession</code> (Application → Cookies), "
            "нажмите <b>«Обновить сессию»</b> или отправьте "
            "<code>/connect MoodleSession=значение</code>."
        ),
        "en": (
            "<b>Connect Moodle</b>\n\n"
            "1. <a href=\"{ext_url}\">Install the Chrome Web Store extension</a> "
            "and sign in to Moodle in that browser.\n"
            "2. Tap \"Connect extension\" and enter the one-time code in the extension.\n\n"
            "Manual connection without the extension:\n"
            "Sign in to Moodle, copy <code>MoodleSession</code> (Application → Cookies), "
            "tap <b>Refresh session</b> or send <code>/connect MoodleSession=value</code>."
        ),
    },
    "pair_prompt": {
        "kk": (
            "<a href=\"{ext_url}\">Chrome кеңейтімін ашып</a>, осы бір реттік кодты енгізіңіз. "
            "Браузерде Moodle-ге кіргеніңізге көз жеткізіңіз.\n"
            "Код 15 минут жарамды.\n"
            "<code>{code}</code>"
        ),
        "ru": (
            "<a href=\"{ext_url}\">Откройте расширение Chrome</a> и введите этот "
            "одноразовый код. Убедитесь, что в браузере выполнен вход в Moodle.\n"
            "Код действует 15 минут.\n"
            "<code>{code}</code>"
        ),
        "en": (
            "<a href=\"{ext_url}\">Open the Chrome extension</a> and enter this one-time code. "
            "Make sure you are signed in to Moodle in that browser.\n"
            "The code is valid for 15 minutes.\n"
            "<code>{code}</code>"
        ),
    },
    "checking_session": {
        "kk": "Moodle сессиясы тексерілуде және курстар жүктелуде...",
        "ru": "Проверяю сессию Moodle и загружаю ваши курсы...",
        "en": "Checking your Moodle session and loading courses...",
    },
    "connect_cooldown": {
        "kk": "Қайта қосу алдында бірнеше секунд күтіңіз.",
        "ru": "Подождите несколько секунд перед повторной попыткой подключения.",
        "en": "Please wait a few seconds before trying to connect again.",
    },
    "check_cooldown": {
        "kk": "Moodle 30 секунд бұрын тексерілді. Деректер өзекті.",
        "ru": "Moodle уже проверен менее 30 секунд назад. Данные актуальны.",
        "en": "Moodle was checked less than 30 seconds ago. Data is up to date.",
    },
    "connect_auth_error": {
        "kk": "Moodle-ге кіру сәтсіз: cookie қате немесе мерзімі өткен. Жаңа MoodleSession алып қайталап көріңіз.",
        "ru": "Не удалось войти в Moodle: cookie неверна или уже истекла. Получите новую MoodleSession и попробуйте снова.",
        "en": "Could not sign in to Moodle: the cookie is invalid or expired. Get a new MoodleSession and try again.",
    },
    "connect_conn_error": {
        "kk": "Moodle-мен байланысу мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "Не удалось связаться с Moodle. Попробуйте позже.",
        "en": "Could not reach Moodle. Please try again later.",
    },
    "connect_lms_error": {
        "kk": "Moodle сессияны растай алмады. Cookie-ді тексеріп қайталап көріңіз.",
        "ru": "Moodle не смог подтвердить сессию. Проверьте cookie и попробуйте снова.",
        "en": "Moodle could not verify the session. Check the cookie and try again.",
    },
    "connect_unknown_error": {
        "kk": "Moodle қосуды аяқтау мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "Не удалось завершить подключение к Moodle. Попробуйте позже.",
        "en": "Could not complete Moodle connection. Please try again later.",
    },
    "session_save_failed": {
        "kk": "Moodle сессиясын қауіпсіз сақтау мүмкін болмады.",
        "ru": "Не удалось безопасно сохранить сессию Moodle.",
        "en": "Could not securely store your Moodle session.",
    },
    "session_updated_title": {
        "kk": "<b>Moodle сессиясы жаңартылды</b>",
        "ru": "<b>Сессия Moodle обновлена</b>",
        "en": "<b>Moodle session updated</b>",
    },
    "connected_title": {
        "kk": "<b>Moodle сәтті қосылды</b>",
        "ru": "<b>Подключение к Moodle выполнено</b>",
        "en": "<b>Moodle connected</b>",
    },
    "courses_count_heading": {
        "kk": "<b>Пәндер ({count}):</b>",
        "ru": "<b>Курсы ({count}):</b>",
        "en": "<b>Courses ({count}):</b>",
    },
    "courses_empty_session": {
        "kk": "Moodle бұл сессия үшін курстар тізімін қайтармады.",
        "ru": "Moodle не вернул список курсов для этой сессии.",
        "en": "Moodle returned no courses for this session.",
    },
    "choose_menu_below": {
        "kk": "\nТөмендегі мәзірден әрекетті таңдаңыз.",
        "ru": "\nВыберите действие в меню ниже.",
        "en": "\nChoose an action from the menu below.",
    },
    "delete_cookie_manual": {
        "kk": "Cookie жазылған бастапқы хабарламаны өшіру мүмкін болмады; қолмен өшіріңіз.",
        "ru": "Не удалось удалить исходное сообщение с cookie; удалите его вручную.",
        "en": "Could not delete the original cookie message; please remove it manually.",
    },
    "disconnected_ok": {
        "kk": "Жеке Moodle сессиясы боттан өшірілді.",
        "ru": "Личная сессия Moodle удалена из бота.",
        "en": "Your personal Moodle session has been removed.",
    },
    "disconnected_none": {
        "kk": "Сізде қосылған Moodle сессиясы жоқ.",
        "ru": "У вас нет подключённой сессии Moodle.",
        "en": "You do not have a connected Moodle session.",
    },
    "check_done_summary": {
        "kk": "<b>Moodle жаңартылды</b>",
        "ru": "<b>Moodle обновлён</b>",
        "en": "<b>Moodle updated</b>",
    },
    "check_counts_line": {
        "kk": "Пәндер: {courses} · бағалар: {grades}",
        "ru": "Курсов: {courses} · оценок: {grades}",
        "en": "Courses: {courses} · grades: {grades}",
    },
    "check_upcoming_line": {
        "kk": "Алдағы мерзімдер: {upcoming}",
        "ru": "Предстоящих дедлайнов: {upcoming}",
        "en": "Upcoming deadlines: {upcoming}",
    },
    "courses_empty_hint": {
        "kk": "<b>Пәндер</b>\nТізім әзірге бос. «Moodle тексеру» батырмасын басыңыз.",
        "ru": "<b>Предметы</b>\nСписок пока пуст. Нажмите «Проверить Moodle».",
        "en": "<b>Courses</b>\nThe list is empty. Tap \"Check Moodle\".",
    },
    "courses_pick_prompt": {
        "kk": "<b>Пәндер · {count}</b>\nТапсырмалар мен бағаларды көру үшін пәнді таңдаңыз:",
        "ru": "<b>Предметы · {count}</b>\nВыберите предмет для просмотра заданий и оценок:",
        "en": "<b>Courses · {count}</b>\nSelect a course to view assignments and grades:",
    },
    "course_not_found": {
        "kk": "Бұл курс сіздің Moodle-де табылмады.",
        "ru": "Курс не найден в вашем Moodle.",
        "en": "Course not found in your Moodle.",
    },
    "invalid_course_id": {
        "kk": "Курс ID қате",
        "ru": "Некорректный ID курса",
        "en": "Invalid course ID",
    },
    "status_personal_title": {
        "kk": "<b>Қосылым күйі</b>",
        "ru": "<b>Состояние подключения</b>",
        "en": "<b>Connection status</b>",
    },
    "status_personal_connected": {
        "kk": "Moodle қосылған. Мәзірден қажетті бөлімді таңдаңыз.",
        "ru": "Moodle подключён. Выберите нужный раздел в меню.",
        "en": "Moodle is connected. Select a section from the menu.",
    },
    "status_personal_refresh_hint": {
        "kk": "Сессия мерзімі өтсе, /connect жіберіңіз немесе Баптауларды ашыңыз.",
        "ru": "Если сессия истекла, отправьте /connect или откройте Настройки.",
        "en": "If your session expired, send /connect or open Settings.",
    },
    "unknown_connected": {
        "kk": "Төмендегі мәзірден әрекетті таңдаңыз.",
        "ru": "Выберите действие в меню ниже.",
        "en": "Choose an action from the menu below.",
    },
    "unknown_unconnected": {
        "kk": "Алдымен «Moodle қосу» батырмасын басыңыз.",
        "ru": "Сначала нажмите «Подключить Moodle».",
        "en": "First tap \"Connect Moodle\".",
    },
    "scholarship_range_err": {
        "kk": "Балдар 0-ден 100-ге дейін болуы тиіс. Мысалы: <code>/scholarship 75 80</code>",
        "ru": "Баллы должны быть в диапазоне от 0 до 100. Пример: <code>/scholarship 75 80</code>",
        "en": "Scores must be between 0 and 100. Example: <code>/scholarship 75 80</code>",
    },
    "scholarship_usage": {
        "kk": "Midterm және Endterm балдарын бос орын арқылы жазыңыз:\n<code>/scholarship [midterm] [endterm]</code>\nМысалы: <code>/scholarship 75 80</code>",
        "ru": "Укажите баллы Midterm и Endterm через пробел:\n<code>/scholarship [midterm] [endterm]</code>\nНапример: <code>/scholarship 75 80</code>",
        "en": "Provide Midterm and Endterm scores separated by a space:\n<code>/scholarship [midterm] [endterm]</code>\nExample: <code>/scholarship 75 80</code>",
    },
}


def t(key: str, lang: str | None = "ru", **kwargs: object) -> str:
    norm = normalize_language(lang)
    entry = _STRINGS[key]
    template = entry.get(norm) or entry["ru"]
    return template.format(**kwargs) if kwargs else template
