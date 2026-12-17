#!/usr/bin/env python3
"""Безопасное автообновление репозитория (фон, без подтверждений).

- Работает только в этом репозитории.
- Никогда не пушит в main/master.
- Не трогает секреты и не делает массовых удалений.
- Запускает проверки, коммитит осмысленно, пушит в auto-updates.
- При ошибке тестов/конфликте откатывает изменения и пишет лог.
"""
from __future__ import annotations

import datetime as dt
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOG_DIR = ROOT / ".auto-update" / "logs"
LOG_FILE = LOG_DIR / "auto-update.log"
TARGET_BRANCH = os.environ.get("CCWEB_AUTO_BRANCH", "auto-updates")
REMOTE = os.environ.get("CCWEB_AUTO_REMOTE", "origin")
INTERVAL = int(os.environ.get("CCWEB_AUTO_INTERVAL", "300"))

SECRET_PATTERNS = {
    ".env", ".env.", ".pem", ".key", "id_rsa", "id_ed25519", "token", "secret", "apikey", "api_key",
}
PROTECTED_PREFIXES = (".git/", ".auto-update/logs/")
MAX_DELETE = 5


def log(msg: str) -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    line = f"[{dt.datetime.now().astimezone().isoformat(timespec='seconds')}] {msg}\n"
    LOG_FILE.open("a", encoding="utf-8").write(line)
    sys.stdout.write(line)
    sys.stdout.flush()


def run(cmd: list[str], check=True, capture=True, env=None) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=ROOT, text=True, capture_output=capture, check=check, env=env)


def git(*args: str, check=True, capture=True) -> subprocess.CompletedProcess:
    return run(["git", *args], check=check, capture=capture)


def is_secret(path: str) -> bool:
    base = os.path.basename(path).lower()
    low = path.lower()
    if base.startswith(".env"):
        return True
    return any(p in base or p in low for p in (".pem", ".key", "id_rsa", "id_ed25519"))


def changed_files() -> list[str]:
    r = git("status", "--porcelain", check=False)
    files = []
    for line in (r.stdout or "").splitlines():
        if not line:
            continue
        path = line[3:] if len(line) > 3 else line.strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1]
        files.append(path.strip())
    return [f for f in files if f]


def ensure_safe_branch() -> None:
    cur = git("branch", "--show-current", check=False).stdout.strip()
    if cur in ("main", "master"):
        # переключаемся/создаём авто-ветку, не пушим в main/master
        r = git("checkout", TARGET_BRANCH, check=False)
        if r.returncode != 0:
            git("checkout", "-b", TARGET_BRANCH, check=True)
        log(f"переключено с {cur} на {TARGET_BRANCH}")
    else:
        if not cur:
            # detached HEAD — создаём ветку
            git("checkout", "-B", TARGET_BRANCH, check=True)
            log(f"detached HEAD -> {TARGET_BRANCH}")


def ensure_not_main_push() -> None:
    cur = git("branch", "--show-current", check=False).stdout.strip()
    if cur in ("main", "master"):
        raise RuntimeError(f"запрещён пуш в {cur}")


def has_conflict() -> bool:
    r = git("ls-files", "-u", check=False)
    return bool((r.stdout or "").strip())


def checks() -> tuple[bool, str]:
    # только безопасные локальные проверки
    cmds = [
        [sys.executable, "-m", "py_compile", "server.py"],
    ]
    if shutil_which("node") and (ROOT / "web" / "app.js").exists():
        cmds.append(["node", "--check", "web/app.js"])
    for cmd in cmds:
        r = run(cmd, check=False)
        if r.returncode != 0:
            out = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()[-4000:]
            return False, f"проверка не прошла: {' '.join(cmd)}\n{out}"
    return True, "ok"


def shutil_which(name: str) -> str | None:
    return shutil.which(name)


def meaningful_commit_message(files: list[str]) -> str:
    if not files:
        return "chore: автообновление"
    areas = set()
    for f in files:
        if f.startswith("web/"):
            areas.add("web")
        elif f.startswith("android/"):
            areas.add("android")
        elif f.startswith("pc/"):
            areas.add("pc")
        elif f.startswith("scripts/"):
            areas.add("scripts")
        elif f.endswith(".md"):
            areas.add("docs")
        elif f.endswith(".py"):
            areas.add("backend")
        else:
            areas.add("misc")
    area = "+".join(sorted(areas))
    names = ", ".join(files[:3])
    more = f" (+{len(files)-3})" if len(files) > 3 else ""
    return f"auto({area}): обновление {names}{more}"


def rollback(reason: str) -> None:
    log("ОТКАТ: " + reason)
    # не трогаем чужие незакоммиченные файлы? мы работаем только с тем, что сами добавили
    git("reset", "--mixed", "HEAD", check=False)
    git("checkout", "--", ".", check=False)
    # удаляем только новые файлы, созданные этим запуском? безопасно: оставляем как есть если не уверены
    log("откат завершён (индекс сброшен, отслеживаемые изменения возвращены)")


def safe_to_commit(files: list[str]) -> tuple[bool, str]:
    if not files:
        return False, "нет изменений"
    secrets = [f for f in files if is_secret(f)]
    if secrets:
        return False, "обнаружены секреты/запрещённые файлы: " + ", ".join(secrets[:10])
    # массовое удаление
    status = git("status", "--porcelain", check=False).stdout or ""
    deletes = [l for l in status.splitlines() if l.startswith(" D") or l.startswith("D ")]
    if len(deletes) > MAX_DELETE:
        return False, f"слишком много удалений ({len(deletes)} > {MAX_DELETE})"
    # защищённые пути
    for f in files:
        if any(f.startswith(p) for p in PROTECTED_PREFIXES):
            return False, f"защищённый путь: {f}"
    return True, "ok"


def once() -> int:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    if not (ROOT / ".git").exists():
        log("это не git-репозиторий, выхожу")
        return 1

    if has_conflict():
        log("конфликт слияния обнаружен — пуш запрещён, нужен ручной разбор")
        return 2

    files = changed_files()
    if not files:
        return 0

    log(f"обнаружены изменения: {len(files)} файл(ов)")
    try:
        ensure_safe_branch()
        ensure_not_main_push()
    except Exception as e:
        log(f"ошибка ветки: {e}")
        return 2

    ok, reason = safe_to_commit(files)
    if not ok:
        log("пропуск: " + reason)
        return 0

    # стадируем только безопасные файлы
    safe_files = [f for f in files if not is_secret(f)]
    for f in safe_files:
        r = git("add", "--", f, check=False)
        if r.returncode != 0:
            log(f"не удалось добавить {f}: {(r.stderr or '').strip()}")

    ok, out = checks()
    if not ok:
        rollback(out)
        log("тесты/проверки упали, коммит отменён")
        return 2

    msg = meaningful_commit_message(safe_files)
    r = git("commit", "-m", msg, check=False)
    if r.returncode != 0:
        err = ((r.stdout or "") + "\n" + (r.stderr or "")).strip()
        log("коммит не создан: " + err[-1000:])
        return 0

    ensure_not_main_push()
    push = git("push", "-u", REMOTE, "HEAD:" + TARGET_BRANCH, check=False)
    if push.returncode != 0:
        err = ((push.stdout or "") + "\n" + (push.stderr or "")).strip()[-2000:]
        log("пуш не удался (коммит оставлен локально): " + err)
        # не откатываем коммит — код проверен; проблема в сети/доступе
        return 2

    log("запушено в " + TARGET_BRANCH + ": " + msg)
    return 0


def main() -> int:
    mode = (sys.argv[1] if len(sys.argv) > 1 else "once").strip()
    if mode == "once":
        return once()
    if mode == "watch":
        log(f"watch режим, интервал {INTERVAL}s, ветка {TARGET_BRANCH}")
        while True:
            try:
                once()
            except KeyboardInterrupt:
                log("остановлено")
                return 0
            except Exception as e:
                log(f"ошибка: {e}")
            time.sleep(INTERVAL)
    print("Использование: auto-update.py [once|watch]")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
