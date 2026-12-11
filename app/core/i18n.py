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
    "request": {
        "kk": "Ұсыныс немесе шағым",
        "ru": "Заявка / отзыв",
        "en": "Send feedback",
    },
    "disconnect": {"kk": "Moodle өшіру", "ru": "Отключить Moodle", "en": "Disconnect Moodle"},
}


def menu_label(key: str, lang: str | None = "ru") -> str:
    return MENU_KEYS[key][normalize_language(lang)]


def menu_variants(key: str) -> tuple[str, ...]:
    return tuple(MENU_KEYS[key].values())


_STRINGS: dict[str, dict[Language, str]] = {
    "feedback_choose_type": {
        "kk": "Өтініш түрін таңдаңыз.",
        "ru": "Выберите тип заявки.",
        "en": "Choose a request type.",
    },
    "feedback_suggestion": {"kk": "Ұсыныс", "ru": "Предложение", "en": "Suggestion"},
    "feedback_complaint": {"kk": "Шағым", "ru": "Жалоба", "en": "Complaint"},
    "feedback_other": {"kk": "Басқа", "ru": "Другое", "en": "Other"},
    "feedback_enter_text": {
        "kk": "Хабарламаңызды бір хабарламамен жіберіңіз. Бас тарту үшін /cancel жазыңыз.",
        "ru": "Напишите сообщение одним сообщением. Чтобы отменить, отправьте /cancel.",
        "en": "Send your message in one message. Send /cancel to stop.",
    },
    "feedback_cancelled": {"kk": "Өтініш тоқтатылды.", "ru": "Создание заявки отменено.", "en": "Request cancelled."},
    "feedback_expired": {"kk": "Өтініш жасау уақыты аяқталды. Қайта бастаңыз.", "ru": "Время на отправку заявки истекло. Начните заново.", "en": "The request timed out. Start again."},
    "feedback_invalid_length": {"kk": "Хабарлама 1-ден 4000 таңбаға дейін болуы керек.", "ru": "Сообщение должно содержать от 1 до 4000 символов.", "en": "Message must contain 1 to 4000 characters."},
    "feedback_rate_limited": {"kk": "Бір сағаттағы өтініштер шегіне жеттіңіз. Кейінірек қайталаңыз.", "ru": "Лимит заявок за час исчерпан. Попробуйте позже.", "en": "Hourly request limit reached. Try again later."},
    "feedback_received": {"kk": "Рақмет! Өтініш әкімші панеліне жіберілді.", "ru": "Спасибо! Заявка отправлена в панель администратора.", "en": "Thanks! Your request was sent to the admin dashboard."},
    "menu_btn_map": {
        "kk": "Карта",
        "ru": "Карта",
        "en": "Map",
    },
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
        "kk": "Жаңарту",
        "ru": "Обновить",
        "en": "Refresh",
    },
    "choose_action": {
        "kk": "Әрекетті таңдаңыз",
        "ru": "Выберите действие",
        "en": "Select an action",
    },
    "use_private_chat": {
        "kk": "Бұл команда тек жеке чатта қолжетімді.",
        "ru": "Данная команда доступна только в личном чате с ботом.",
        "en": "This command is only available in a private chat with the bot.",
    },
    "open_private_chat": {
        "kk": "Өтініш, ботты жеке чатта ашыңыз.",
        "ru": "Пожалуйста, откройте бота в личном чате.",
        "en": "Please open the bot in a private chat.",
    },
    "access_revoked": {
        "kk": "<b>Қолжетімділік шектелген</b>\n\nӘкімші бұл ботқа қолжетімділікті кері қайтарды.",
        "ru": "<b>Доступ к боту отозван</b>\n\nАдминистратор ограничил ваш доступ к боту.",
        "en": "<b>Access revoked</b>\n\nAn administrator has revoked your access to this bot.",
    },
    "access_revoked_short": {
        "kk": "Ботқа қолжетімділік кері қайтарылды.",
        "ru": "Доступ к боту отозван администратором.",
        "en": "Access to the bot has been revoked.",
    },
    "moodle_restored_students": {
        "kk": "<b>Moodle-мен байланыс қалпына келтірілді</b>\n\nБот қайтадан қалыпты режимде жұмыс істеп тұр, бағалар мен дедлайндар туралы хабарламалар жалғасады.",
        "ru": "<b>Подключение к Moodle восстановлено</b>\n\nБот снова работает в штатном режиме, уведомления об оценках и дедлайнах возобновлены.",
        "en": "<b>Moodle connection restored</b>\n\nThe bot is back to normal operation and notifications have resumed.",
    },
    "personal_not_configured": {
        "kk": "<b>Функция бапталмаған</b>\n\nЖеке Moodle аккаунттарын қосу әкімші тарапынан әлі іске қосылмаған.",
        "ru": "<b>Функция не настроена</b>\n\nПодключение личных учётных записей Moodle в настоящее время не активировано администратором.",
        "en": "<b>Feature not configured</b>\n\nPersonal Moodle accounts are not enabled yet by the system administrator.",
    },
    "personal_not_configured_short": {
        "kk": "Жеке аккаунттар бапталмаған.",
        "ru": "Личные учётные записи не настроены.",
        "en": "Personal accounts are not configured.",
    },
    "moodle_not_connected": {
        "kk": "<b>Moodle жүйесі қосылмаған</b>\n\nЖұмысты бастау үшін «Moodle қосу» батырмасын таңдаңыз.",
        "ru": "<b>Учётная запись Moodle не подключена</b>\n\nДля начала работы выберите пункт «Подключить Moodle».",
        "en": "<b>Moodle account not connected</b>\n\nSelect \"Connect Moodle\" to begin.",
    },
    "connect_first_short": {
        "kk": "Алдымен /connect командасы арқылы Moodle жүйесін қосыңыз.",
        "ru": "Сначала выполните подключение к Moodle через команду /connect.",
        "en": "Connect your Moodle account first via /connect.",
    },
    "session_decrypt_failed": {
        "kk": "<b>Сессияны өңдеу қатесі</b>\n\nСақталған сессияны оқу мүмкін болмады. /connect арқылы cookie мәнін қайта жіберіңіз.",
        "ru": "<b>Ошибка обработки сессии</b>\n\nНе удалось расшифровать сохранённую сессию. Отправьте cookie повторно через команду /connect.",
        "en": "<b>Session decryption failed</b>\n\nCould not decrypt the stored session. Please resubmit your cookie via /connect.",
    },
    "moodle_fetch_failed": {
        "kk": "<b>Деректерді алу қатесі</b>\n\nMoodle серверінен деректерді жүктеу мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "<b>Ошибка получения данных</b>\n\nНе удалось загрузить сведения из Moodle. Повторите попытку позже.",
        "en": "<b>Data retrieval failed</b>\n\nCould not retrieve data from Moodle. Please try again later.",
    },
    "device_snapshot_pending": {
        "ru": "Данные Moodle ещё не получены. Откройте расширение и нажмите «Проверить сейчас».",
        "en": "Moodle data has not arrived yet. Open the extension and select Check now.",
        "kk": "Moodle деректері әлі алынбады. Кеңейтімді ашып, «Қазір тексеру» түймесін басыңыз.",
    },
    "device_snapshot_available": {
        "ru": "Данные Moodle получены. Чтобы обновить их, нажмите «Проверить сейчас» в расширении.",
        "en": "Moodle data is available. To refresh it, select Check now in the extension.",
        "kk": "Moodle деректері алынды. Жаңарту үшін кеңейтімде «Қазір тексеру» түймесін басыңыз.",
    },
    "moodle_fetch_failed_check": {
        "kk": "<b>Деректерді алу қатесі</b>\n\nMoodle деректерін алу мүмкін болмады. Сессияның өзектілігін тексеріп, кейінірек қайталап көріңіз.",
        "ru": "<b>Ошибка получения данных</b>\n\nНе удалось загрузить данные из Moodle. Проверьте актуальность сессии и повторите попытку позже.",
        "en": "<b>Data retrieval failed</b>\n\nCould not fetch Moodle data. Verify your session and try again later.",
    },
    "session_expired_alert": {
        "kk": "Moodle сессиясының мерзімі аяқталды.",
        "ru": "Срок действия сессии Moodle истёк.",
        "en": "Your Moodle session has expired.",
    },
    "expired_title": {
        "kk": "<b>Moodle сессиясы аяқталды</b>",
        "ru": "<b>Сессия Moodle завершена</b>",
        "en": "<b>Moodle session ended</b>",
    },
    "expired_reason": {
        "kk": "<b>Себебі:</b> Moodle порталынан шығу орындалған немесе сервер тарапынан ескі сессия токендері жойылған.",
        "ru": "<b>Причина:</b> выполнен выход на портале Moodle либо сервером аннулированы устаревшие токены сессии.",
        "en": "<b>Reason:</b> you signed out on the Moodle portal or the server invalidated older session tokens.",
    },
    "expired_hint_paired": {
        "kk": (
            "<b>Қалпына келтіру тәртібі:</b>\n"
            "Кеңейтімі бар браузерде <b>«Moodle ашу»</b> батырмасы арқылы порталға кіріңіз — "
            "сессия автоматты түрде жаңартылады.\n"
            "Қажет болған жағдайда күйді тексеру немесе cookie мәнін қолмен енгізу үшін <b>«Сессияны жаңарту»</b> батырмасын пайдаланыңыз."
        ),
        "ru": (
            "<b>Порядок восстановления:</b>\n"
            "Перейдите по кнопке <b>«Открыть Moodle»</b> в браузере с установленным расширением и выполните вход — "
            "сессия будет восстановлена автоматически.\n"
            "Для проверки состояния или передачи cookie вручную нажмите <b>«Обновить сессию»</b>."
        ),
        "en": (
            "<b>Recovery instructions:</b>\n"
            "Tap <b>Open Moodle</b> below in the browser with the extension installed and sign in — "
            "your session will be restored automatically.\n"
            "Alternatively, tap <b>Refresh session</b> to verify status or submit a cookie manually."
        ),
    },
    "expired_hint_device_api": {
        "kk": (
            "<b>Қалпына келтіру тәртібі:</b>\n"
            "Хабарландыруларды қайта іске қосу үшін <b>«Moodle ашу»</b> батырмасы арқылы аккаунтқа кіріп, "
            "<b>«Сессияны жаңарту»</b> батырмасын таңдаңыз (немесе автоматты жаңарту үшін кеңейтімді қосыңыз)."
        ),
        "ru": (
            "<b>Порядок восстановления:</b>\n"
            "Для возобновления уведомлений перейдите по кнопке <b>«Открыть Moodle»</b>, выполните вход в систему "
            "и нажмите <b>«Обновить сессию»</b> (либо подключите расширение для автоматического обновления)."
        ),
        "en": (
            "<b>Recovery instructions:</b>\n"
            "To resume notifications, tap <b>Open Moodle</b>, sign in to your account, and tap "
            "<b>Refresh session</b> (or connect the browser extension for automatic renewal)."
        ),
    },
    "expired_hint_manual": {
        "kk": (
            "<b>Қалпына келтіру тәртібі:</b>\n"
            "Хабарландыруларды қайта іске қосу үшін <b>«Moodle ашу»</b> батырмасы арқылы жүйеге кіріп, "
            "<b>«Сессияны жаңарту»</b> батырмасын басыңыз (немесе /connect командасын жіберіңіз)."
        ),
        "ru": (
            "<b>Порядок восстановления:</b>\n"
            "Для возобновления уведомлений откройте портал через <b>«Открыть Moodle»</b>, выполните вход "
            "и нажмите <b>«Обновить сессию»</b> (или используйте команду /connect)."
        ),
        "en": (
            "<b>Recovery instructions:</b>\n"
            "To resume notifications, open <b>Open Moodle</b>, sign in, and tap "
            "<b>Refresh session</b> (or send /connect)."
        ),
    },
    "session_restored_auto": {
        "kk": (
            "<b>Moodle сессиясы автоматты түрде қалпына келтірілді</b>\n\n"
            "Браузер кеңейтімі өзекті сессияны сәтті жіберді. Барлық хабарландырулар қайта іске қосылды."
        ),
        "ru": (
            "<b>Сессия Moodle восстановлена автоматически</b>\n\n"
            "Расширение браузера передало актуальную сессию. Мониторинг и доставка уведомлений возобновлены."
        ),
        "en": (
            "<b>Moodle session restored automatically</b>\n\n"
            "The browser extension synced an active session. Monitoring and notifications have been resumed."
        ),
    },
    "session_active_now": {
        "kk": (
            "<b>Moodle сессиясы белсенді</b>\n\n"
            "Жүйемен байланыс расталды. Тапсырмалар, мерзімдер және бағалар бойынша хабарландырулар қалыпты режимде жұмыс істеуде."
        ),
        "ru": (
            "<b>Сессия Moodle активна</b>\n\n"
            "Подключение к системе подтверждено. Уведомления о заданиях, сроках сдачи и оценках работают в штатном режиме."
        ),
        "en": (
            "<b>Moodle session is active</b>\n\n"
            "Connection verified. Notifications for assignments, deadlines, and grades are active."
        ),
    },
    "session_active_toast": {
        "kk": "Сессия белсенді",
        "ru": "Сессия Moodle активна",
        "en": "Session is active",
    },
    "refresh_transient_error": {
        "kk": (
            "<b>Тексеру кезіндегі уақытша қате</b>\n\n"
            "Қазіргі уақытта Moodle серверімен байланыс орнату мүмкін болмады. "
            "Сәл кейінірек <b>«Қайта тексеру»</b> батырмасын басыңыз немесе жаңа <code>MoodleSession</code> cookie мәнін келесі хабарламамен жіберіңіз."
        ),
        "ru": (
            "<b>Временная ошибка при проверке</b>\n\n"
            "В настоящий момент не удалось установить соединение с сервером Moodle. "
            "Повторите попытку через <b>«Проверить снова»</b> либо отправьте новую cookie <code>MoodleSession</code> следующим сообщением."
        ),
        "en": (
            "<b>Temporary verification error</b>\n\n"
            "Could not establish a connection to the Moodle server right now. "
            "Tap <b>Check again</b> shortly, or send a new <code>MoodleSession</code> cookie in your next message."
        ),
    },
    "refresh_paired_prompt": {
        "kk": (
            "<b>Moodle сессиясын жаңарту</b>\n\n"
            "Ағымдағы сессия жарамсыз немесе мерзімі өткен.\n\n"
            "<b>1-тәсіл (автоматты):</b> кеңейтімі бар браузерде <b>«Moodle ашу»</b> батырмасын басып кіріңіз — "
            "кеңейтім жаңа сессияны жібереді, одан кейін <b>«Қайта тексеру»</b> батырмасын таңдаңыз.\n\n"
            "<b>2-тәсіл (қолмен):</b> <code>MoodleSession</code> мәнін көшіріп, "
            "<b>келесі хабарламамен жіберіңіз</b> (/connect командасынсыз)."
        ),
        "ru": (
            "<b>Обновление сессии Moodle</b>\n\n"
            "Текущая сессия неактивна или истекла.\n\n"
            "<b>Способ 1 (автоматический):</b> нажмите <b>«Открыть Moodle»</b> в браузере с расширением и авторизуйтесь — "
            "расширение передаст сессию автоматически, после чего нажмите <b>«Проверить снова»</b>.\n\n"
            "<b>Способ 2 (вручную):</b> скопируйте значение <code>MoodleSession</code> и "
            "<b>отправьте его следующим сообщением</b> (без команды /connect)."
        ),
        "en": (
            "<b>Refresh Moodle session</b>\n\n"
            "The current session is inactive or expired.\n\n"
            "<b>Method 1 (automatic):</b> tap <b>Open Moodle</b> in the browser with the extension and sign in — "
            "the extension will sync the session automatically, then tap <b>Check again</b>.\n\n"
            "<b>Method 2 (manual):</b> copy the <code>MoodleSession</code> value and "
            "<b>send it in your next message</b> (without /connect)."
        ),
    },
    "refresh_manual_prompt": {
        "kk": (
            "<b>Moodle сессиясын жаңарту</b>\n\n"
            "1. <b>«Moodle ашу»</b> батырмасын басып, есептік жазбаға кіріңіз.\n"
            "2. <code>MoodleSession</code> мәнін көшіріңіз (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Келесі хабарламамен жіберіңіз</b> (/connect командасын енгізу қажет емес)."
        ),
        "ru": (
            "<b>Обновление сессии Moodle</b>\n\n"
            "1. Нажмите <b>«Открыть Moodle»</b> и авторизуйтесь в учётной записи.\n"
            "2. Скопируйте значение <code>MoodleSession</code> (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Отправьте его следующим сообщением</b> (вводить команду /connect не требуется)."
        ),
        "en": (
            "<b>Refresh Moodle session</b>\n\n"
            "1. Tap <b>Open Moodle</b> and sign in to your account.\n"
            "2. Copy the <code>MoodleSession</code> value (DevTools → Application → Cookies → lms.astanait.edu.kz).\n"
            "3. <b>Send it in your next message</b> (the /connect command is not required)."
        ),
    },
    "refresh_manual_ext_hint": {
        "kk": "\n\nCookie мәнін қолмен көшірмеу үшін <b>«Кеңейтімді қосу»</b> батырмасын таңдаңыз.",
        "ru": "\n\nДля автоматической передачи без копирования cookie выберите <b>«Подключить расширение»</b>.",
        "en": "\n\nTo avoid copying cookies manually, select <b>Connect extension</b>.",
    },
    "refresh_cancelled": {
        "kk": "<b>Әрекет тоқтатылды</b>\n\nСессияны жаңарту рәсімі тоқтатылды.",
        "ru": "<b>Операция отменена</b>\n\nОбновление сессии отменено.",
        "en": "<b>Operation cancelled</b>\n\nSession refresh cancelled.",
    },
    "nothing_to_cancel": {
        "kk": "Тоқтатылатын белсенді операция жоқ.",
        "ru": "Активные операции для отмены отсутствуют.",
        "en": "There is no active operation to cancel.",
    },
    "awaited_slash_hint": {
        "kk": "<b>Енгізу күтілуде</b>\n\n<code>MoodleSession</code> cookie мәні күтілуде. Мәнді хабарламамен жіберіңіз немесе «Болдырмау» батырмасын басыңыз.",
        "ru": "<b>Ожидание ввода</b>\n\nОжидается значение cookie <code>MoodleSession</code>. Отправьте его сообщением или нажмите «Отмена».",
        "en": "<b>Input expected</b>\n\nWaiting for the <code>MoodleSession</code> cookie value. Send it as a message or tap Cancel.",
    },
    "invalid_cookie_awaiting": {
        "kk": "<b>Деректер пішімі қате</b>\n\n<code>MoodleSession</code> пішімі дұрыс емес (бос орындар мен тырнақшаларға жол берілмейді). Тек cookie мәнін жіберіңіз немесе «Болдырмау» батырмасын басыңыз.",
        "ru": "<b>Некорректный формат данных</b>\n\nНекорректный формат <code>MoodleSession</code> (пробелы и кавычки не допускаются). Отправьте только значение cookie или нажмите «Отмена».",
        "en": "<b>Invalid data format</b>\n\nInvalid <code>MoodleSession</code> format (spaces and quotes are not allowed). Send only the cookie value or tap Cancel.",
    },
    "language_updated_toast": {
        "kk": "Тіл жаңартылды: Қазақша.",
        "ru": "Выбран русский язык.",
        "en": "Language updated: English.",
    },
    "start_owner_connected": {
        "kk": (
            "<b>Moodle ақпараттық жүйесі</b>\n\n"
            "Қосылым белсенді · пәндер: <b>{count}</b>.\n"
            "Бот тапсырмаларды, тапсыру мерзімдерін және бағаларды бақылайды.\n\n"
            "Қажетті бөлімді төмендегі мәзірден таңдаңыз."
        ),
        "ru": (
            "<b>Информационный портал Moodle</b>\n\n"
            "Подключение к системе активно · предметов: <b>{count}</b>.\n"
            "Бот обеспечивает автоматический контроль новых заданий, сроков сдачи и выставленных оценок.\n\n"
            "Выберите действие в меню ниже."
        ),
        "en": (
            "<b>Moodle Information Portal</b>\n\n"
            "Connection active · courses: <b>{count}</b>.\n"
            "The bot monitors new assignments, submission deadlines, and grades.\n\n"
            "Select an option from the menu below."
        ),
    },
    "start_owner_uninitialized": {
        "kk": (
            "<b>Moodle ақпараттық жүйесі</b>\n\n"
            "Пәндерді жүктеу және хабарландыруларды қосу үшін «Moodle тексеру» батырмасын басыңыз.\n"
            "«Пәндер» бөлімінде тапсырмалар мен бағаларды көре аласыз."
        ),
        "ru": (
            "<b>Информационный портал Moodle</b>\n\n"
            "Для загрузки дисциплин и активации уведомлений выберите «Проверить Moodle».\n"
            "В разделе «Предметы» отображаются задания и ведомость оценок по каждому курсу."
        ),
        "en": (
            "<b>Moodle Information Portal</b>\n\n"
            "Select Check Moodle to load courses and enable notifications.\n"
            "Open Courses to see assignments and grades."
        ),
    },
    "start_connected": {
        "kk": (
            "<b>Moodle ақпараттық жүйесі</b>\n\n"
            "Есептік жазба сәтті қосылған. Бот жаңа тапсырмалар, тапсыру мерзімдері және қойылған бағалар туралы уақтылы хабарлап отырады.\n\n"
            "Қажетті бөлімді төмендегі мәзірден таңдаңыз."
        ),
        "ru": (
            "<b>Информационный портал Moodle</b>\n\n"
            "Подключение к системе активно. Бот обеспечивает автоматический контроль новых заданий, сроков сдачи и выставленных оценок.\n\n"
            "Выберите необходимый раздел в меню ниже."
        ),
        "en": (
            "<b>Moodle Information Portal</b>\n\n"
            "Your account connection is active. The bot monitors new assignments, submission deadlines, and updated grades.\n\n"
            "Select an option from the menu below."
        ),
    },
    "start_unconnected": {
        "kk": (
            "<b>Moodle ақпараттық жүйесі</b>\n\n"
            "Тапсырмалар, мерзімдер және бағалар туралы жедел хабарландырулар алу үшін Moodle есептік жазбаңызды қосу қажет.\n\n"
            "<b>Автоматты қосылу (ұсынылады):</b>\n"
            "<a href=\"{ext_url}\">Chrome кеңейтімін орнатыңыз</a>, браузерде Moodle жүйесіне кіріңіз және мәзірде «Кеңейтімді қосу» батырмасын басыңыз.\n\n"
            "<b>Қолмен қосылу:</b>\n"
            "Команданы пайдаланыңыз: <code>/connect MoodleSession=сіздің_cookie</code>."
        ),
        "ru": (
            "<b>Информационный портал Moodle</b>\n\n"
            "Для получения уведомлений о заданиях, сроках сдачи и оценках необходимо подключить учётную запись Moodle.\n\n"
            "<b>Автоматическое подключение (рекомендуется):</b>\n"
            "<a href=\"{ext_url}\">Установите расширение для Chrome</a>, выполните вход в Moodle в браузере и нажмите «Подключить расширение» в меню.\n\n"
            "<b>Ручное подключение:</b>\n"
            "Используйте команду <code>/connect MoodleSession=ваша_cookie</code>."
        ),
        "en": (
            "<b>Moodle Information Portal</b>\n\n"
            "Connect your Moodle account to receive notifications on assignments, deadlines, and grades.\n\n"
            "<b>Automatic setup (recommended):</b>\n"
            "<a href=\"{ext_url}\">Install the Chrome extension</a>, sign in to Moodle in that browser, and select \"Connect extension\" from the menu.\n\n"
            "<b>Manual setup:</b>\n"
            "Use the command <code>/connect MoodleSession=your_cookie</code>."
        ),
    },
    "help_body": {
        "kk": (
            "<b>Бот бойынша ресми анықтама</b>\n\n"
            "<b>Негізгі бөлімдер</b>\n"
            "• <b>Пәндер</b> — оқылатын курстар тізімі, тапсырмалар және ағымдағы бағалар.\n"
            "• <b>Мерзімдер</b> — алдағы дедлайндар кестесі (<code>/deadlines all</code> тапсырылған жұмыстарды да көрсетеді).\n"
            "• <b>Соңғы бағалар</b> — соңғы қойылған нәтижелер тізімі (<code>/grades recent</code>).\n"
            "• <b>Шәкіртақы</b> — курстар немесе қолмен енгізу арқылы болжамды есептеу, мысалы: <code>/scholarship 75 80</code>.\n"
            "• <b>Профиль</b> — студенттің аты-жөні, тобы және бірегей баркоды.\n"
            "• <b>Moodle тексеру</b> — деректерді кезектен тыс жаңарту.\n"
            "• <b>Баптаулар</b> — интерфейс тілі, хабарландыру сүзгілері, мерзім еске салғыштары, тыныш уақыт және қосылым.\n\n"
            "<b>Қолжетімді командалар</b>\n"
            "<code>/start</code>, <code>/help</code>, <code>/settings</code>, <code>/connect</code>, "
            "<code>/connect_device</code>, <code>/profile</code>, <code>/check</code>, "
            "<code>/courses</code>, <code>/grades</code>, <code>/deadlines</code>, <code>/scholarship</code>, "
            "<code>/status</code>, <code>/disconnect</code>."
        ),
        "ru": (
            "<b>Справочное руководство</b>\n\n"
            "<b>Разделы меню</b>\n"
            "• <b>Предметы</b> — перечень изучаемых курсов, задания и ведомость оценок.\n"
            "• <b>Сроки сдачи</b> — график предстоящих дедлайнов (<code>/deadlines all</code> включает сданные работы).\n"
            "• <b>Последние оценки</b> — актуальный список последних результатов (<code>/grades recent</code>).\n"
            "• <b>Стипендия</b> — расчёт по курсам или по введённым баллам Midterm и Endterm, например: <code>/scholarship 75 80</code>.\n"
            "• <b>Профиль</b> — ФИО, учебная группа и баркод обучающегося.\n"
            "• <b>Проверить Moodle</b> — внеочередная синхронизация данных.\n"
            "• <b>Настройки</b> — язык интерфейса (қаз/рус/eng), уведомления, параметры дедлайнов, тихий режим и управление подключением.\n\n"
            "<b>Команды управления</b>\n"
            "<code>/start</code>, <code>/help</code>, <code>/settings</code>, <code>/connect</code>, "
            "<code>/connect_device</code>, <code>/profile</code>, <code>/check</code>, <code>/courses</code>, "
            "<code>/grades</code>, <code>/deadlines</code>, <code>/scholarship</code>, <code>/status</code>, <code>/disconnect</code>."
        ),
        "en": (
            "<b>Reference Guide</b>\n\n"
            "<b>Menu Sections</b>\n"
            "• <b>Courses</b> — list of enrolled courses, assignments, and grades.\n"
            "• <b>Deadlines</b> — upcoming submission schedule (<code>/deadlines all</code> includes submitted items).\n"
            "• <b>Recent grades</b> — latest grade updates (<code>/grades recent</code>).\n"
            "• <b>Scholarship</b> — course-based calculation or manual check, e.g. <code>/scholarship 75 80</code>.\n"
            "• <b>Profile</b> — student full name, academic group, and barcode.\n"
            "• <b>Check Moodle</b> — run an immediate data synchronization.\n"
            "• <b>Settings</b> — language (kk/ru/en), notification preferences, deadline alerts, quiet hours, and connection.\n\n"
            "<b>Available Commands</b>\n"
            "<code>/start</code>, <code>/help</code>, <code>/settings</code>, <code>/connect</code>, "
            "<code>/connect_device</code>, <code>/profile</code>, <code>/check</code>, <code>/courses</code>, "
            "<code>/grades</code>, <code>/deadlines</code>, <code>/scholarship</code>, <code>/status</code>, <code>/disconnect</code>."
        ),
    },
    "connect_instruction": {
        "kk": (
            "<b>Moodle жүйесіне қосылу</b>\n\n"
            "<b>Автоматты тәсіл:</b>\n"
            "1. <a href=\"{ext_url}\">Chrome Web Store дүкенінен кеңейтімді орнатыңыз</a> "
            "және осы браузерде Moodle жүйесіне кіріңіз.\n"
            "2. «Кеңейтімді қосу» батырмасын таңдап, берілген бір реттік кодты енгізіңіз.\n\n"
            "<b>Қолмен қосылу:</b>\n"
            "Moodle порталына кіріп, <code>MoodleSession</code> cookie мәнін көшіріңіз (DevTools → Application → Cookies), "
            "одан кейін <b>«Сессияны жаңарту»</b> батырмасын басыңыз немесе <code>/connect MoodleSession=мәні</code> командасын жіберіңіз."
        ),
        "ru": (
            "<b>Подключение к системе Moodle</b>\n\n"
            "<b>Автоматический способ:</b>\n"
            "1. <a href=\"{ext_url}\">Установите расширение из Chrome Web Store</a> "
            "и авторизуйтесь в Moodle в данном браузере.\n"
            "2. Выберите «Подключить расширение» в меню (или кнопку ниже) и введите полученный код.\n\n"
            "<b>Ручной способ:</b>\n"
            "Выполните вход в Moodle, скопируйте значение cookie <code>MoodleSession</code> (DevTools → Application → Cookies), "
            "нажмите <b>«Обновить сессию»</b> или отправьте "
            "<code>/connect MoodleSession=значение</code>."
        ),
        "en": (
            "<b>Moodle Account Connection</b>\n\n"
            "<b>Automatic setup:</b>\n"
            "1. <a href=\"{ext_url}\">Install the Chrome Web Store extension</a> "
            "and sign in to Moodle in that browser.\n"
            "2. Select \"Connect extension\" and enter the generated pairing code.\n\n"
            "<b>Manual setup:</b>\n"
            "Sign in to Moodle, copy the <code>MoodleSession</code> cookie (DevTools → Application → Cookies), "
            "tap <b>Refresh session</b> or send <code>/connect MoodleSession=value</code>."
        ),
    },
    "pair_prompt": {
        "kk": (
            "<b>Кеңейтімді байланыстыру коды</b>\n\n"
            "<a href=\"{ext_url}\">Chrome кеңейтімін ашып</a>, төмендегі бір реттік кодты енгізіңіз. "
            "Браузерде Moodle жүйесіне кіргеніңізді тексеріңіз.\n"
            "Код 15 минут жарамды:\n"
            "<code>{code}</code>"
        ),
        "ru": (
            "<b>Код привязки расширения</b>\n\n"
            "<a href=\"{ext_url}\">Откройте расширение Chrome</a> и введите указанный "
            "одноразовый код. Убедитесь, что в браузере выполнен вход в Moodle.\n"
            "Код действует 15 минут:\n"
            "<code>{code}</code>"
        ),
        "en": (
            "<b>Extension Pairing Code</b>\n\n"
            "<a href=\"{ext_url}\">Open the Chrome extension</a> and enter this one-time code. "
            "Verify that you are signed in to Moodle in that browser.\n"
            "The code is valid for 15 minutes:\n"
            "<code>{code}</code>"
        ),
    },
    "checking_session": {
        "kk": "Moodle сессиясы тексерілуде және курстар тізімі жүктелуде...",
        "ru": "Выполняется проверка сессии Moodle и загрузка курсов...",
        "en": "Verifying Moodle session and loading courses...",
    },
    "connect_cooldown": {
        "kk": "Қайта қосылу әрекеті алдында бірнеше секунд күтуіңізді сұраймыз.",
        "ru": "Пожалуйста, подождите несколько секунд перед повторной попыткой подключения.",
        "en": "Please wait a few seconds before attempting to reconnect.",
    },
    "check_cooldown": {
        "kk": "Moodle 30 секунд бұрын тексерілген. Деректер өзекті.",
        "ru": "Синхронизация с Moodle выполнена менее 30 секунд назад. Данные актуальны.",
        "en": "Moodle was synchronized less than 30 seconds ago. Data is up to date.",
    },
    "connect_auth_error": {
        "kk": "<b>Авторизация қатесі</b>\n\nMoodle жүйесіне кіру мүмкін болмады: cookie қате немесе мерзімі өткен. Жаңа <code>MoodleSession</code> мәнін алып қайталап көріңіз.",
        "ru": "<b>Ошибка авторизации</b>\n\nНе удалось войти в Moodle: cookie недействительна либо истекла. Получите актуальную <code>MoodleSession</code> и повторите попытку.",
        "en": "<b>Authorization failed</b>\n\nCould not authenticate in Moodle: the cookie is invalid or expired. Obtain a fresh <code>MoodleSession</code> and try again.",
    },
    "connect_conn_error": {
        "kk": "<b>Қосылу қатесі</b>\n\nMoodle серверімен байланыс орнату мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "<b>Ошибка соединения</b>\n\nНе удалось установить связь с сервером Moodle. Повторите попытку позже.",
        "en": "<b>Connection error</b>\n\nCould not reach the Moodle server. Please try again later.",
    },
    "connect_lms_error": {
        "kk": "<b>Тексеру қатесі</b>\n\nMoodle сессияны растай алмады. Cookie мәнін тексеріп қайталап көріңіз.",
        "ru": "<b>Ошибка проверки</b>\n\nMoodle не подтвердил сессию. Проверьте значение cookie и повторите попытку.",
        "en": "<b>Verification error</b>\n\nMoodle could not confirm the session. Verify the cookie value and try again.",
    },
    "connect_unknown_error": {
        "kk": "<b>Жүйелік қате</b>\n\nMoodle қосылуын аяқтау мүмкін болмады. Кейінірек қайталап көріңіз.",
        "ru": "<b>Системная ошибка</b>\n\nНе удалось завершить подключение к Moodle. Повторите попытку позже.",
        "en": "<b>System error</b>\n\nCould not complete Moodle connection. Please try again later.",
    },
    "session_save_failed": {
        "kk": "<b>Сақтау қатесі</b>\n\nMoodle сессиясын қауіпсіз сақтау мүмкін болмады.",
        "ru": "<b>Ошибка сохранения</b>\n\nНе удалось безопасно сохранить сессию Moodle.",
        "en": "<b>Storage error</b>\n\nCould not securely store the Moodle session.",
    },
    "session_updated_title": {
        "kk": "<b>Moodle сессиясы жаңартылды</b>",
        "ru": "<b>Сессия Moodle обновлена</b>",
        "en": "<b>Moodle session updated</b>",
    },
    "connected_title": {
        "kk": "<b>Moodle жүйесіне қосылу сәтті орындалды</b>",
        "ru": "<b>Подключение к Moodle выполнено</b>",
        "en": "<b>Moodle connected successfully</b>",
    },
    "courses_count_heading": {
        "kk": "<b>Пәндер ({count}):</b>",
        "ru": "<b>Курсы ({count}):</b>",
        "en": "<b>Courses ({count}):</b>",
    },
    "courses_empty_session": {
        "kk": "Осы сессия бойынша Moodle курстар тізімін қайтармады.",
        "ru": "Для текущей сессии система Moodle не вернула перечень курсов.",
        "en": "Moodle returned no courses for this session.",
    },
    "choose_menu_below": {
        "kk": "\nТөмендегі мәзірден қажетті бөлімді таңдаңыз.",
        "ru": "\nВыберите необходимый раздел в меню ниже.",
        "en": "\nSelect an option from the menu below.",
    },
    "delete_cookie_manual": {
        "kk": "Cookie жазылған бастапқы хабарламаны автоматты түрде жою мүмкін болмады; оны қолмен өшіруіңізді сұраймыз.",
        "ru": "Автоматическое удаление исходного сообщения с cookie недоступно; рекомендуется удалить его вручную.",
        "en": "Automatic deletion of the cookie message failed; please delete it manually.",
    },
    "disconnected_ok": {
        "kk": "<b>Қосылым өшірілді</b>\n\nЖеке Moodle сессиясы бот жадынан толық жойылды.",
        "ru": "<b>Подключение отключено</b>\n\nЛичная сессия Moodle удалена из системы.",
        "en": "<b>Disconnected</b>\n\nYour personal Moodle session has been removed.",
    },
    "disconnected_none": {
        "kk": "Қосылған Moodle сессиясы табылмады.",
        "ru": "Подключённая сессия Moodle не обнаружена.",
        "en": "No connected Moodle session was found.",
    },
    "check_done_summary": {
        "kk": "<b>Moodle деректері жаңартылды</b>",
        "ru": "<b>Синхронизация Moodle завершена</b>",
        "en": "<b>Moodle synchronization complete</b>",
    },
    "check_counts_line": {
        "kk": "Пәндер: <b>{courses}</b> · бағалар: <b>{grades}</b>",
        "ru": "Курсов: <b>{courses}</b> · оценок: <b>{grades}</b>",
        "en": "Courses: <b>{courses}</b> · grades: <b>{grades}</b>",
    },
    "check_upcoming_line": {
        "kk": "Алдағы мерзімдер: <b>{upcoming}</b>",
        "ru": "Предстоящих дедлайнов: <b>{upcoming}</b>",
        "en": "Upcoming deadlines: <b>{upcoming}</b>",
    },
    "courses_empty_hint": {
        "kk": "<b>Пәндер</b>\n\nКурстар тізімі бос. «Moodle тексеру» батырмасын таңдаңыз.",
        "ru": "<b>Предметы</b>\n\nСписок курсов пуст. Выберите «Проверить Moodle» для загрузки данных.",
        "en": "<b>Courses</b>\n\nThe course list is empty. Select \"Check Moodle\" to synchronize.",
    },
    "courses_pick_prompt": {
        "kk": "<b>Пәндер · {count}</b>\n\nТапсырмалар мен бағаларды қарау үшін пәнді таңдаңыз:",
        "ru": "<b>Предметы · {count}</b>\n\nВыберите дисциплину для просмотра заданий и оценок:",
        "en": "<b>Courses · {count}</b>\n\nSelect a course to view assignments and grades:",
    },
    "course_not_found": {
        "kk": "Көрсетілген пән сіздің Moodle тізіміңізде табылмады.",
        "ru": "Указанный курс не найден в вашем профиле Moodle.",
        "en": "The requested course was not found in your Moodle profile.",
    },
    "invalid_course_id": {
        "kk": "Пән идентификаторы қате",
        "ru": "Некорректный идентификатор курса",
        "en": "Invalid course identifier",
    },
    "status_personal_title": {
        "kk": "<b>Қосылым күйі</b>",
        "ru": "<b>Состояние подключения</b>",
        "en": "<b>Connection status</b>",
    },
    "status_personal_connected": {
        "kk": "Moodle жүйесіне қосылу белсенді. Мәзірден қажетті бөлімді таңдаңыз.",
        "ru": "Подключение к Moodle активно. Выберите необходимый раздел в меню.",
        "en": "Moodle connection is active. Select a section from the menu.",
    },
    "status_personal_refresh_hint": {
        "kk": "Сессия мерзімі өткен жағдайда /connect командасын немесе «Баптаулар» бөлімін пайдаланыңыз.",
        "ru": "При истечении срока действия сессии используйте /connect или раздел «Настройки».",
        "en": "If your session expires, use /connect or open Settings.",
    },
    "unknown_connected": {
        "kk": "Төмендегі мәзірден қажетті әрекетті таңдаңыз.",
        "ru": "Выберите действие в меню ниже.",
        "en": "Select an action from the menu below.",
    },
    "unknown_unconnected": {
        "kk": "Жұмысты бастау үшін «Moodle қосу» батырмасын таңдаңыз.",
        "ru": "Для начала работы выберите «Подключить Moodle».",
        "en": "Select \"Connect Moodle\" to get started.",
    },
    "scholarship_range_err": {
        "kk": "<b>Деректер қатесі</b>\n\nБалдар 0-ден 100-ге дейін болуы тиіс. Мысалы: <code>/scholarship 75 80</code>",
        "ru": "<b>Некорректные значения</b>\n\nБаллы должны находиться в диапазоне от 0 до 100. Пример: <code>/scholarship 75 80</code>",
        "en": "<b>Invalid values</b>\n\nScores must be between 0 and 100. Example: <code>/scholarship 75 80</code>",
    },
    "scholarship_usage": {
        "kk": (
            "<b>Шәкіртақыны қолмен есептеу</b>\n\n"
            "Финалға дейінгі болжам:\n<code>/scholarship [midterm] [endterm]</code>\n"
            "Қорытынды бағамен есептеу:\n<code>/scholarship [midterm] [endterm] [final]</code>\n"
            "Мысалы: <code>/scholarship 75 80</code> немесе <code>/scholarship 75 80 85</code>"
        ),
        "ru": (
            "<b>Ручной расчёт стипендии</b>\n\n"
            "Прогноз перед финалом:\n<code>/scholarship [midterm] [endterm]</code>\n"
            "Итоговый расчёт с финалом:\n<code>/scholarship [midterm] [endterm] [final]</code>\n"
            "Пример: <code>/scholarship 75 80</code> или <code>/scholarship 75 80 85</code>"
        ),
        "en": (
            "<b>Manual scholarship calculation</b>\n\n"
            "Pre-final forecast:\n<code>/scholarship [midterm] [endterm]</code>\n"
            "Complete calculation with final:\n<code>/scholarship [midterm] [endterm] [final]</code>\n"
            "Example: <code>/scholarship 75 80</code> or <code>/scholarship 75 80 85</code>"
        ),
    },
}


def t(key: str, lang: str | None = "ru", **kwargs: object) -> str:
    norm = normalize_language(lang)
    entry = _STRINGS[key]
    template = entry.get(norm) or entry["ru"]
    return template.format(**kwargs) if kwargs else template
