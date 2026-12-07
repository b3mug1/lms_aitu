from __future__ import annotations

import argparse
import asyncio
import json
import os
import plistlib
import subprocess
import sys
from collections.abc import Callable
from getpass import getpass
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app.lms.base import LMSAuthError
from app.lms.moodle_web import open_moodle_profile

LABEL = "moodle-notifier.personal-session"
APP_DIR = Path.home() / "Library" / "Application Support" / "Moodle Notifier"
CONFIG = APP_DIR / "device.json"


def https_url(value: str) -> str:
    parts = urlsplit(value)
    if parts.scheme != "https" or not parts.hostname or parts.username is not None or parts.query or parts.fragment:
        raise argparse.ArgumentTypeError("Use an HTTPS URL without credentials or query parameters")
    return value.rstrip("/")


async def submit(api_url: str, route: str, token: str, cookie: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(
            f"{api_url}/v1/{route}", headers={"Authorization": f"Bearer {token}"},
            json={"cookie": cookie},
        )
    if response.status_code == 401:
        raise RuntimeError("Код истёк или привязка отозвана. Получите новый код через /pair_mac и подключите Mac снова.")
    if response.status_code == 409:
        raise RuntimeError("Войдите в тот аккаунт Moodle, который привязан к боту.")
    if response.status_code == 422:
        raise RuntimeError("Сервер не подтвердил сессию Moodle. Повторите вход в браузере.")
    if response.status_code not in (200, 204):
        raise RuntimeError(f"Сервер недоступен или вернул ошибку ({response.status_code}).")
    return response


def read_pairing_code() -> str:
    return getpass("Введите код /pair_mac из своего чата с ботом: ")


async def sync_device(args: argparse.Namespace, read_code: Callable[[], str] = read_pairing_code) -> bool:
    if args.action == "pair":
        print("Войдите в свой Moodle в окне браузера.")
        cookie = await open_moodle_profile(args.moodle, APP_DIR / "browser", interactive=True)
        code = read_code().strip()
        if not code:
            return False
        response = await submit(args.api, "pair", code, cookie)
        config = {"api": args.api, "moodle": args.moodle, "token": response.json()["device_token"]}
        temp = CONFIG.with_suffix(".tmp")
        with temp.open("w", encoding="utf-8", opener=private_file) as file:
            json.dump(config, file)
        temp.replace(CONFIG)
        print("Moodle подключён. Запустите команду install для фонового обновления.")
        return True

    if not CONFIG.is_file():
        raise RuntimeError("Сначала подключите Mac командой pair.")
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    cookie = await open_moodle_profile(
        https_url(config["moodle"]), APP_DIR / "browser", interactive=args.action == "login"
    )
    await submit(https_url(config["api"]), "session", config["token"], cookie)
    print("Сессия Moodle передана боту.")
    return True


def private_file(path: str, flags: int) -> int:
    return os.open(path, flags | os.O_NOFOLLOW, 0o600)


def manage_launch_agent(install: bool) -> None:
    agents = Path.home() / "Library" / "LaunchAgents"
    path = agents / f"{LABEL}.plist"
    domain = f"gui/{os.getuid()}"
    subprocess.run(["/bin/launchctl", "bootout", f"{domain}/{LABEL}"], check=False, capture_output=True)
    if not install:
        path.unlink(missing_ok=True)
        return
    if not CONFIG.is_file():
        raise RuntimeError("Сначала подключите Mac командой pair.")
    agents.mkdir(parents=True, exist_ok=True)
    path.write_bytes(plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [sys.executable, "-m", "app.moodle_mac", "refresh"],
        "StartInterval": 300,
        "RunAtLoad": True,
        "EnvironmentVariables": {
            key: os.environ[key] for key in ("PLAYWRIGHT_BROWSERS_PATH",) if key in os.environ
        },
        "StandardOutPath": str(APP_DIR / "refresh.log"),
        "StandardErrorPath": str(APP_DIR / "refresh.log"),
    }))
    subprocess.run(["/bin/launchctl", "bootstrap", domain, str(path)], check=True)


def mac_dialog(message: str, mode: str = "notice") -> str | None:
    script = """
on run argv
    set promptText to item 1 of argv
    set dialogMode to item 2 of argv
    if dialogMode is "code" then
        return text returned of (display dialog promptText default answer "" with hidden answer ¬
            buttons {"Отмена", "Подключить"} default button "Подключить" cancel button "Отмена" with title "Moodle Notifier")
    else if dialogMode is "menu" then
        return button returned of (display dialog promptText ¬
            buttons {"Закрыть", "Подключить заново", "Войти в Moodle"} ¬
            default button "Войти в Moodle" cancel button "Закрыть" with title "Moodle Notifier")
    else if dialogMode is "start" then
        display dialog promptText buttons {"Отмена", "Открыть Moodle"} ¬
            default button "Открыть Moodle" cancel button "Отмена" with title "Moodle Notifier"
        return "start"
    else
        display dialog promptText buttons {"OK"} default button "OK" with title "Moodle Notifier"
        return "ok"
    end if
end run
"""
    result = subprocess.run(
        ["/usr/bin/osascript", "-e", script, message, mode],
        capture_output=True, text=True, encoding="utf-8",
    )
    if result.returncode:
        if "(-128)" in result.stderr:
            return None
        raise RuntimeError("Не удалось открыть окно Moodle Notifier.")
    return result.stdout.strip()


def with_profile_lock(args: argparse.Namespace, read_code: Callable[[], str] = read_pairing_code) -> bool:
    import fcntl

    with (APP_DIR / "lock").open("a", opener=private_file) as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if args.action != "refresh":
                raise RuntimeError("Обновление уже идёт. Откройте приложение через минуту.") from None
            return False
        return asyncio.run(sync_device(args, read_code))


def run_gui(args: argparse.Namespace) -> None:
    def read_code() -> str:
        return mac_dialog(
            "В личном чате с Telegram-ботом отправьте /pair_mac и вставьте сюда полученный код.",
            "code",
        ) or ""

    try:
        if CONFIG.is_file():
            choice = mac_dialog("Mac уже привязан. Откройте Moodle, если нужно восстановить вход.", "menu")
            if choice is None:
                return
            args.action = "login" if choice == "Войти в Moodle" else "pair"
        else:
            if mac_dialog("Войдите в свой Moodle в браузере, чтобы подключить уведомления.", "start") is None:
                return
            args.action = "pair"
        if not with_profile_lock(args, read_code):
            return
        manage_launch_agent(install=True)
        mac_dialog("Moodle подключён. Фоновое обновление включено.")
    except LMSAuthError:
        mac_dialog("Вход в Moodle не завершён. Откройте приложение и войдите снова.")
    except (httpx.HTTPError, OSError, subprocess.CalledProcessError):
        mac_dialog("Не удалось подключиться или включить обновление. Попробуйте открыть приложение ещё раз.")
    except RuntimeError as exc:
        mac_dialog(str(exc))


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal Moodle session for macOS")
    commands = parser.add_subparsers(dest="action", required=True)
    pair = commands.add_parser("pair")
    pair.add_argument("--api", required=True, type=https_url)
    pair.add_argument("--moodle", required=True, type=https_url)
    gui = commands.add_parser("gui")
    gui.add_argument("--api", required=True, type=https_url)
    gui.add_argument("--moodle", required=True, type=https_url)
    for action in ("login", "refresh", "install", "uninstall"):
        commands.add_parser(action)
    args = parser.parse_args()
    if sys.platform != "darwin":
        parser.error("This client is intended for macOS.")
    os.umask(0o077)
    APP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        if args.action == "gui":
            run_gui(args)
            return
        if args.action in ("install", "uninstall"):
            manage_launch_agent(args.action == "install")
            return
        with_profile_lock(args)
    except LMSAuthError:
        sys.exit("Требуется вход в Moodle. Запустите python -m app.moodle_mac login.")
    except (httpx.HTTPError, OSError):
        sys.exit("Не удалось связаться с сервером или открыть локальный профиль.")
    except RuntimeError as exc:
        sys.exit(str(exc))


if __name__ == "__main__":
    main()
