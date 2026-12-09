"""AI-assisted error triage, TokenHarbor analysis, and strictly guarded Level-3 auto-heal."""

from __future__ import annotations

import argparse
import ast
import difflib
import hashlib
import json
import logging
import re
import sys
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path, PurePosixPath
from time import monotonic

import httpx
from aiogram import Bot
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.logging import read_service_logs
from app.storage.models import AIHealEventModel

logger = logging.getLogger(__name__)

# Strict whitelist: ONLY LMS HTML/REST parsers and notification diff helpers may be auto-patched.
AUTOFIX_FILE_WHITELIST: frozenset[str] = frozenset(
    {
        "app/lms/moodle_web.py",
        "app/lms/utils.py",
        "app/lms/moodle_rest.py",
        "app/notifications/attendance.py",
        "app/notifications/course_files.py",
    }
)

FORBIDDEN_PATH_PREFIXES: tuple[str, ...] = (
    ".env",
    ".git",
    ".github",
    "app/core",
    "app/storage",
    "app/web",
    "app/bot",
    "app/main",
    "app/moodle_",
    "app/webhook",
    "scripts",
    "tests",
    "pyproject.toml",
    "Dockerfile",
    "docker-compose",
)

MAX_AUTOFIX_CHANGED_LINES = 80
_MAX_CONTEXT_CHARS = 18000

_TRANSIENT_MARKERS: tuple[str, ...] = (
    "LMSAuthError",
    "LMSConnectionError",
    "TimeoutException",
    "ConnectError",
    "ReadTimeout",
    "WriteTimeout",
    "RemoteProtocolError",
    "TelegramRetryAfter",
    "TelegramNetworkError",
    "TelegramBadRequest",
    "TelegramForbiddenError",
    "502 Bad Gateway",
    "503 Service Unavailable",
    "504 Gateway Timeout",
    "Failed to send recovery notice",
)

_FORBIDDEN_IMPORTS: frozenset[str] = frozenset(
    {
        "os",
        "sys",
        "subprocess",
        "ctypes",
        "socket",
        "pickle",
        "marshal",
        "importlib",
        "sqlite3",
        "sqlalchemy",
        "shutil",
        "pathlib",
        "httpx",
        "asyncio",
    }
)

_FORBIDDEN_CALLS_OR_ATTRS: frozenset[str] = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "__import__",
        "open",
        "system",
        "popen",
        "spawn",
        "environ",
        "getenv",
        "setenv",
        "create_engine",
        "text",
        "connect",
        "remove",
        "unlink",
        "rmdir",
    }
)

_RE_THK = re.compile(r"thk_(?:live|test)_[A-Za-z0-9_-]+")
_RE_GH = re.compile(r"(?:gh[pousr]_[A-Za-z0-9_]+|github_pat_[A-Za-z0-9_]+)")
_RE_TG_TOKEN = re.compile(r"\b\d{6,14}:[A-Za-z0-9_-]{20,}\b")
_RE_PG_URL = re.compile(r"postgres(?:ql)?(?:\+[a-z0-9_]+)?://[^\s\"']+", re.IGNORECASE)
_RE_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_RE_FRAME_FILE = re.compile(r'File\s+"[^"]*?(app[/\\][A-Za-z0-9_./\\-]+\.py)"')
_RE_HEX_ID = re.compile(r"\b0x[0-9a-fA-F]+\b")
_RE_DIGITS = re.compile(r"\b\d{5,}\b")


@dataclass(slots=True)
class PatchValidationResult:
    valid: bool
    reason: str
    normalized_path: str | None = None
    diff_text: str = ""
    new_content: str = ""


@dataclass(slots=True)
class AIAnalysisResult:
    diagnosis: str
    fixable: bool
    target_file: str | None = None
    search_block: str = ""
    replace_block: str = ""
    summary: str = ""


def normalize_repo_path(path_str: str | None) -> str | None:
    """Normalize a candidate relative path and reject traversal or absolute paths."""
    if not path_str:
        return None
    raw = path_str.strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        return None
    posix = PurePosixPath(raw)
    if posix.is_absolute() or any(part in ("", ".", "..") for part in posix.parts):
        return None
    return posix.as_posix()


def is_whitelisted_autofix_path(path_str: str | None) -> bool:
    """Return True strictly when path matches the explicit parser whitelist."""
    norm = normalize_repo_path(path_str)
    if norm is None:
        return False
    if any(norm == prefix or norm.startswith(prefix) for prefix in FORBIDDEN_PATH_PREFIXES):
        return False
    return norm in AUTOFIX_FILE_WHITELIST


def _collect_ast_symbols(source: str) -> tuple[Counter[str], Counter[str]]:
    """Count top-level/nested imported modules and sensitive call/attribute names."""
    tree = ast.parse(source)
    imports: Counter[str] = Counter()
    calls_attrs: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imports[alias.name.split(".")[0]] += 1
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports[node.module.split(".")[0]] += 1
        elif isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                calls_attrs[node.func.id] += 1
            elif isinstance(node.func, ast.Attribute):
                calls_attrs[node.func.attr] += 1
        elif isinstance(node, ast.Attribute):
            calls_attrs[node.attr] += 1
    return imports, calls_attrs


def validate_autofix_patch(
    target_file: str | None,
    search_block: str,
    replace_block: str,
    *,
    original_content: str,
    max_changed_lines: int = MAX_AUTOFIX_CHANGED_LINES,
) -> PatchValidationResult:
    """Deterministically verify whitelist, diff bounds, syntax, and forbidden AST additions."""
    norm_path = normalize_repo_path(target_file)
    if not norm_path or not is_whitelisted_autofix_path(norm_path):
        return PatchValidationResult(
            valid=False,
            reason=f"Файл {target_file!r} вне белого списка авто-исправлений.",
            normalized_path=norm_path,
        )

    if not search_block or not search_block.strip():
        return PatchValidationResult(
            valid=False,
            reason="Пустой search_block не допускается.",
            normalized_path=norm_path,
        )
    if search_block == replace_block:
        return PatchValidationResult(
            valid=False,
            reason="Патч не содержит изменений.",
            normalized_path=norm_path,
        )

    occurrences = original_content.count(search_block)
    if occurrences != 1:
        return PatchValidationResult(
            valid=False,
            reason=f"Фрагмент search_block найден {occurrences} раз (требуется ровно 1).",
            normalized_path=norm_path,
        )

    new_content = original_content.replace(search_block, replace_block, 1)
    diff_lines = list(
        difflib.unified_diff(
            original_content.splitlines(),
            new_content.splitlines(),
            fromfile=f"a/{norm_path}",
            tofile=f"b/{norm_path}",
            lineterm="",
        )
    )
    changed_count = sum(
        1
        for line in diff_lines
        if (line.startswith("+") and not line.startswith("+++"))
        or (line.startswith("-") and not line.startswith("---"))
    )
    if changed_count > max_changed_lines:
        return PatchValidationResult(
            valid=False,
            reason=f"Превышен лимит размера патча ({changed_count} > {max_changed_lines} строк).",
            normalized_path=norm_path,
        )

    try:
        old_imports, old_calls = _collect_ast_symbols(original_content)
        new_imports, new_calls = _collect_ast_symbols(new_content)
    except SyntaxError as exc:
        return PatchValidationResult(
            valid=False,
            reason=f"Синтаксическая ошибка в сгенерированном коде: {exc.msg}",
            normalized_path=norm_path,
        )

    for mod in _FORBIDDEN_IMPORTS:
        if new_imports[mod] > old_imports[mod]:
            return PatchValidationResult(
                valid=False,
                reason=f"Запрещено добавлять импорт '{mod}' через авто-фикс.",
                normalized_path=norm_path,
            )

    for sym in _FORBIDDEN_CALLS_OR_ATTRS:
        if new_calls[sym] > old_calls[sym]:
            return PatchValidationResult(
                valid=False,
                reason=f"Запрещено добавлять вызов/атрибут '{sym}' через авто-фикс.",
                normalized_path=norm_path,
            )

    return PatchValidationResult(
        valid=True,
        reason="ok",
        normalized_path=norm_path,
        diff_text="\n".join(diff_lines),
        new_content=new_content,
    )


def sanitize_text_for_ai(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Strip credentials, tokens, cookies, DB URIs, and personal emails before LLM calls."""
    cleaned = text
    for secret in extra_secrets:
        if secret and len(secret) >= 6:
            cleaned = cleaned.replace(secret, "[redacted]")
    cleaned = _RE_THK.sub("[redacted-ai-key]", cleaned)
    cleaned = _RE_GH.sub("[redacted-gh-token]", cleaned)
    cleaned = _RE_TG_TOKEN.sub("[redacted-tg-token]", cleaned)
    cleaned = _RE_PG_URL.sub("postgresql://[redacted]", cleaned)
    cleaned = _RE_EMAIL.sub("[redacted-email]", cleaned)
    return cleaned


def compute_error_fingerprint(logger_name: str, message: str) -> str:
    """Compute a stable SHA-256 fingerprint for deduplicating recurring error tracebacks."""
    frames = _RE_FRAME_FILE.findall(message)
    tail_frame = frames[-1].replace("\\", "/") if frames else ""
    lines = [line.strip() for line in message.splitlines() if line.strip()]
    exception_line = lines[-1] if lines else ""
    normalized_exc = _RE_HEX_ID.sub("0x?", _RE_DIGITS.sub("<N>", exception_line))[:240]
    raw = f"{logger_name}|{tail_frame}|{normalized_exc}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:32]


def should_auto_analyze_log_entry(entry: dict[str, str]) -> bool:
    """Return True only for code/parser failures, skipping transient network/auth noise."""
    level = (entry.get("level") or "").upper()
    if level not in ("ERROR", "CRITICAL"):
        return False
    logger_name = entry.get("logger") or ""
    if logger_name.startswith("app.core.ai_healer"):
        return False
    msg = entry.get("message") or ""
    if not msg:
        return False
    if any(marker in msg for marker in _TRANSIENT_MARKERS):
        return False
    return "Traceback" in msg or "Error" in msg or "Exception" in msg


def infer_whitelisted_file_from_error(message: str) -> str | None:
    """Pick the deepest whitelisted repo file referenced in a traceback, if any."""
    candidates = [m.replace("\\", "/") for m in _RE_FRAME_FILE.findall(message)]
    for path in reversed(candidates):
        if is_whitelisted_autofix_path(path):
            return path
    return None


def _extract_json_object(raw_text: str) -> dict[str, object]:
    stripped = raw_text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError("LLM response did not contain a JSON object")
    data = json.loads(stripped[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("LLM JSON payload must be an object")
    return data


async def analyze_error_with_tokenharbor(
    *,
    api_key: str,
    api_base_url: str,
    model: str,
    error_message: str,
    source_file: str | None,
    source_excerpt: str | None,
    timeout_seconds: float = 25.0,
) -> AIAnalysisResult:
    """Ask TokenHarbor (deepseek-v4.1-flash:free) for root cause diagnosis and optional safe patch."""
    whitelist_list = ", ".join(sorted(AUTOFIX_FILE_WHITELIST))
    system_prompt = (
        "Ты — инженер сопровождения Python-бота Moodle Telegram Notifier. "
        "Отвечай СТРОГО одним JSON-объектом без markdown-комментариев.\n"
        "Схема ответа:\n"
        '{"diagnosis": "краткий диагноз причины на русском (1-3 предложения)", '
        '"fixable": true/false, '
        '"target_file": "относительный путь из белого списка или null", '
        '"search_block": "точный фрагмент исходного файла для замены (1..40 строк)", '
        '"replace_block": "исправленный фрагмент", '
        '"summary": "краткое описание правки на русском"}\n'
        f"Разрешённый белый список файлов для патча: {whitelist_list}.\n"
        "Строгие запреты: НЕ трогай auth, шифрование, БД, настройки, роутеры, Telegram handlers; "
        "НЕ добавляй импорты (os, sys, subprocess, httpx, sqlalchemy, eval, exec, open).\n"
        "Если ошибка сетевая/внешняя, вне белого списка или требует ручного вмешательства — "
        'ставь "fixable": false и пустые поля патча.'
    )

    user_parts = [f"Лог ошибки:\n{error_message[:4000]}"]
    if source_file and source_excerpt:
        user_parts.append(f"Файл {source_file}:\n```python\n{source_excerpt[:_MAX_CONTEXT_CHARS]}\n```")

    endpoint = f"{api_base_url.rstrip('/')}/chat/completions"
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": "\n\n".join(user_parts)},
        ],
        "temperature": 0.1,
        "max_tokens": 1400,
    }
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        resp = await client.post(
            endpoint,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json=payload,
        )
        resp.raise_for_status()
        body = resp.json()

    content = body["choices"][0]["message"]["content"]
    parsed = _extract_json_object(content)
    return AIAnalysisResult(
        diagnosis=str(parsed.get("diagnosis") or "").strip()[:1200],
        fixable=bool(parsed.get("fixable", False)),
        target_file=str(parsed["target_file"]).strip() if parsed.get("target_file") else None,
        search_block=str(parsed.get("search_block") or ""),
        replace_block=str(parsed.get("replace_block") or ""),
        summary=str(parsed.get("summary") or "").strip()[:400],
    )


async def dispatch_github_autofix(
    *,
    repo: str,
    github_token: str,
    payload: dict[str, object],
    timeout_seconds: float = 15.0,
) -> None:
    """Trigger the GitHub Actions ai-autoheal workflow via repository_dispatch."""
    url = f"https://api.github.com/repos/{repo}/dispatches"
    async with httpx.AsyncClient(timeout=timeout_seconds) as client:
        resp = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {github_token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={"event_type": "ai-autofix", "client_payload": payload},
        )
        resp.raise_for_status()


def _collect_secret_values(settings: Settings) -> tuple[str, ...]:
    secrets: list[str] = [settings.telegram_bot_token.get_secret_value()]
    for attr in (
        settings.moodle_token,
        settings.moodle_password,
        settings.moodle_session_cookie,
        settings.moodle_cookie_encryption_key,
        settings.telegram_webhook_secret,
        settings.ai_api_key,
        settings.ai_github_token,
    ):
        if attr is not None:
            secrets.append(attr.get_secret_value())
    return tuple(secrets)


async def _notify_owner_safe(bot: Bot | None, chat_id: int, text: str) -> None:
    if bot is None:
        return
    try:
        await bot.send_message(chat_id=chat_id, text=text)
    except Exception:
        logger.debug("Failed to deliver AI monitoring notification to owner")


_LAST_SCAN_BY_DB: dict[str, float] = {}


async def run_ai_heal_cycle(
    settings: Settings,
    session_factory: async_sessionmaker[AsyncSession],
    bot: Bot | None = None,
    *,
    repo_root: Path | None = None,
    min_interval_seconds: float = 30.0,
) -> dict[str, int]:
    """Scan recent service logs for runtime errors, triage with AI, and enforce Level-3 gates."""
    stats = {"checked": 0, "diagnosed": 0, "dispatched": 0, "blocked": 0, "rate_limited": 0}
    if not settings.ai_enabled or settings.ai_api_key is None:
        return stats

    now_mono = monotonic()
    last_scan = _LAST_SCAN_BY_DB.get(settings.database_url, 0.0)
    if min_interval_seconds > 0 and (now_mono - last_scan) < min_interval_seconds:
        return stats
    _LAST_SCAN_BY_DB[settings.database_url] = now_mono

    entries = read_service_logs(settings.service_log_dir, service="all", level="ERROR", limit=20)
    candidates = [entry for entry in entries if should_auto_analyze_log_entry(entry)]
    if not candidates:
        return stats

    # Process at most one fresh error fingerprint per cycle to protect API quota and RAM.
    secrets = _collect_secret_values(settings)
    now = datetime.now(timezone.utc)
    cooldown_cutoff = now - timedelta(seconds=settings.ai_cooldown_seconds)
    hour_cutoff = now - timedelta(hours=1)
    root = repo_root or Path.cwd()

    for entry in candidates:
        stats["checked"] += 1
        sanitized_msg = sanitize_text_for_ai(entry["message"], secrets)
        fingerprint = compute_error_fingerprint(entry.get("logger", ""), sanitized_msg)

        async with session_factory() as session:
            existing = await session.scalar(
                select(AIHealEventModel.id)
                .where(
                    AIHealEventModel.fingerprint == fingerprint,
                    AIHealEventModel.created_at >= cooldown_cutoff,
                )
                .limit(1)
            )
            if existing is not None:
                continue

            recent_deploys = int(
                await session.scalar(
                    select(func.count(AIHealEventModel.id)).where(
                        AIHealEventModel.status.in_(("dispatched", "deployed")),
                        AIHealEventModel.created_at >= hour_cutoff,
                    )
                )
                or 0
            )

        inferred_file = infer_whitelisted_file_from_error(sanitized_msg)
        source_excerpt: str | None = None
        if inferred_file and (root / inferred_file).is_file():
            source_excerpt = (root / inferred_file).read_text(encoding="utf-8", errors="replace")

        try:
            analysis = await analyze_error_with_tokenharbor(
                api_key=settings.ai_api_key.get_secret_value(),
                api_base_url=settings.ai_api_base_url,
                model=settings.ai_model,
                error_message=sanitized_msg,
                source_file=inferred_file,
                source_excerpt=source_excerpt,
                timeout_seconds=settings.request_timeout_seconds,
            )
        except Exception as exc:
            logger.warning("TokenHarbor AI error analysis failed: %s", type(exc).__name__)
            return stats

        status = "diagnosed"
        target_path: str | None = None
        diff_text = ""
        block_reason = ""
        deployed_flag = False

        if settings.ai_autofix_enabled and analysis.fixable:
            if recent_deploys >= settings.ai_max_deploys_per_hour:
                status = "rate_limited"
                block_reason = (
                    f"Достигнут часовой лимит авто-деплоев "
                    f"({recent_deploys}/{settings.ai_max_deploys_per_hour})."
                )
                stats["rate_limited"] += 1
            else:
                norm_target = normalize_repo_path(analysis.target_file)
                if not norm_target or not is_whitelisted_autofix_path(norm_target):
                    status = "blocked"
                    block_reason = f"Файл {analysis.target_file!r} запрещён белым списком."
                    stats["blocked"] += 1
                elif not (root / norm_target).is_file():
                    status = "blocked"
                    block_reason = f"Файл {norm_target} не найден."
                    stats["blocked"] += 1
                else:
                    orig = (root / norm_target).read_text(encoding="utf-8", errors="replace")
                    check = validate_autofix_patch(
                        norm_target,
                        analysis.search_block,
                        analysis.replace_block,
                        original_content=orig,
                    )
                    if not check.valid:
                        status = "blocked"
                        block_reason = check.reason
                        stats["blocked"] += 1
                    elif settings.ai_github_repo and settings.ai_github_token is not None:
                        target_path = check.normalized_path
                        diff_text = check.diff_text
                        try:
                            await dispatch_github_autofix(
                                repo=settings.ai_github_repo,
                                github_token=settings.ai_github_token.get_secret_value(),
                                payload={
                                    "fingerprint": fingerprint,
                                    "target_file": target_path,
                                    "search_block": analysis.search_block,
                                    "replace_block": analysis.replace_block,
                                    "diagnosis": analysis.diagnosis[:500],
                                    "summary": analysis.summary[:240],
                                    "error_summary": sanitized_msg[:1200],
                                    "max_deploys_per_hour": settings.ai_max_deploys_per_hour,
                                },
                            )
                            status = "dispatched"
                            deployed_flag = True
                            stats["dispatched"] += 1
                        except Exception as exc:
                            status = "failed"
                            block_reason = f"Ошибка отправки в GitHub CI: {type(exc).__name__}"
                    else:
                        status = "diagnosed"
                        target_path = check.normalized_path
                        diff_text = check.diff_text
                        block_reason = (
                            "Патч прошёл проверку, но AI_GITHUB_REPO/AI_GITHUB_TOKEN не заданы "
                            "(авто-мерж требует CI)."
                        )

        if status == "diagnosed":
            stats["diagnosed"] += 1

        async with session_factory() as session:
            session.add(
                AIHealEventModel(
                    fingerprint=fingerprint,
                    service=entry.get("service", "bot"),
                    logger_name=entry.get("logger", ""),
                    error_summary=sanitized_msg[:1500],
                    target_file=target_path or analysis.target_file,
                    status=status,
                    diagnosis=analysis.diagnosis[:1500],
                    patch_diff=diff_text[:4000] if diff_text else None,
                    deployed=deployed_flag,
                    created_at=now,
                )
            )
            await session.commit()

        lines = [
            "<b>ИИ-мониторинг · Анализ сбоя</b>",
            "",
            f"<b>Сервис:</b> {escape(entry.get('service', 'bot'))}",
            f"<b>Сигнатура:</b> <code>{fingerprint[:12]}</code>",
            f"<b>Диагноз:</b> {escape(analysis.diagnosis or 'Причина определена по логу.')}",
        ]
        if target_path:
            lines.append(f"<b>Файл:</b> <code>{escape(target_path)}</code>")
        if status == "dispatched":
            lines.append(
                "<b>Действие:</b> Патч прошёл белый список и AST-проверку; "
                "отправлен в GitHub Actions на прогон pytest, авто-мерж и редеплой."
            )
        elif block_reason:
            lines.append(f"<b>Ограничение:</b> {escape(block_reason)}")
        await _notify_owner_safe(bot, settings.telegram_chat_id, "\n".join(lines))
        break

    return stats


def _cli_main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify or apply guarded AI autofix patches in CI.")
    parser.add_argument("--payload-file", required=True, help="JSON file with target_file/search_block/replace_block")
    parser.add_argument("--apply", action="store_true", help="Write verified replacement into target_file")
    args = parser.parse_args(argv)

    data = json.loads(Path(args.payload_file).read_text(encoding="utf-8"))
    target_file = str(data.get("target_file") or "")
    search_block = str(data.get("search_block") or "")
    replace_block = str(data.get("replace_block") or "")

    norm_path = normalize_repo_path(target_file)
    if not norm_path or not is_whitelisted_autofix_path(norm_path):
        print(f"REJECTED: {target_file!r} is outside AUTOFIX_FILE_WHITELIST", file=sys.stderr)
        return 2

    target_path = Path(norm_path)
    if not target_path.is_file():
        print(f"REJECTED: file not found: {norm_path}", file=sys.stderr)
        return 2

    original = target_path.read_text(encoding="utf-8")
    result = validate_autofix_patch(
        norm_path,
        search_block,
        replace_block,
        original_content=original,
    )
    if not result.valid:
        print(f"REJECTED: {result.reason}", file=sys.stderr)
        return 3

    if args.apply:
        target_path.write_text(result.new_content, encoding="utf-8")
    print(f"VERIFIED: {result.normalized_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli_main())
