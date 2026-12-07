#!/bin/bash
set -eu
umask 077
export PATH="/usr/bin:/bin:/usr/sbin:/sbin"
resources="$(cd "$(dirname "$0")/../Resources" && pwd)"
state="$HOME/Library/Application Support/Moodle Notifier"
runtime="$state/runtime"
python="$runtime/bin/python"
wheel="$resources/moodle_tg_notifier-0.1.0-py3-none-any.whl"
uv="$resources/uv-$(uname -m)"
mkdir -p "$state"
cd "$state"
export UV_NO_CONFIG=1
export UV_PYTHON_INSTALL_DIR="$state/python"
export UV_CACHE_DIR="$state/cache"
export PLAYWRIGHT_BROWSERS_PATH="$state/browsers"
# A LaunchAgent also needs this path when opening Chromium.
unset PYTHONPATH PYTHONHOME VIRTUAL_ENV

show_error() {
    /usr/bin/osascript -e 'display dialog "Не удалось запустить Moodle Notifier. Проверьте подключение к интернету и откройте приложение снова." buttons {"OK"} with title "Moodle Notifier"' >/dev/null
}

if [ ! -x "$uv" ]; then
    show_error
    exit 1
fi
checksum="$(/usr/bin/shasum -a 256 "$wheel" | /usr/bin/cut -d ' ' -f 1)"
installed="$(cat "$state/runtime-wheel.sha256" 2>/dev/null || true)"
if [ "$checksum" != "$installed" ] || [ ! -x "$python" ]; then
    /usr/bin/osascript -e 'display dialog "При первом запуске Moodle Notifier скачает Python и браузер для входа в Moodle. Это может занять несколько минут." buttons {"Отмена", "Продолжить"} default button "Продолжить" cancel button "Отмена" with title "Moodle Notifier"' >/dev/null 2>&1 || exit 0
    if ! {
        "$uv" venv --python 3.12 --managed-python --allow-existing "$runtime" &&
        "$uv" pip install --python "$python" --reinstall-package moodle-tg-notifier "${wheel}[sso]" &&
        "$python" -m playwright install chromium &&
        printf '%s\n' "$checksum" > "$state/runtime-wheel.sha256"
    } > "$state/install.log" 2>&1; then
        show_error
        exit 1
    fi
fi
if ! "$python" -m app.moodle_mac gui --api https://moodle-api.b3mug1.dev --moodle https://lms.astanait.edu.kz; then
    show_error
    exit 1
fi
