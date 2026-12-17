#!/usr/bin/env python3
"""
ccweb — свой Claude Code для веба.

Один файл, только стандартная библиотека Python.
Запуск:  python3 server.py
Открыть: http://127.0.0.1:8777

Модель: любой OpenAI-совместимый API.
  CCWEB_API_BASE  (по умолчанию https://openrouter.ai/api/v1)
  CCWEB_API_KEY
  CCWEB_MODEL     (по умолчанию deepseek/deepseek-chat)
  CCWEB_WORKDIR   (папка проекта, по умолчанию текущая)
"""

import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
import uuid
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"


def _app_home() -> Path:
    """Домашняя папка приложения: в proot $HOME указывает на /root, а ключи лежат в домашней папке MargyCode."""
    for candidate in (
        os.environ.get("CCWEB_HOME"),
        "/data/user/0/cat.narezany.margycode/files/home",
        str(Path.home()),
    ):
        if candidate and Path(candidate).is_dir():
            return Path(candidate)
    return Path.home()


APP_HOME = _app_home()
STORE = Path(os.environ.get("CCWEB_STORE", APP_HOME / ".ccweb"))
SESSIONS = STORE / "sessions"
SESSIONS.mkdir(parents=True, exist_ok=True)
SKILLS_DIR = STORE / "skills"
SKILLS_DIR.mkdir(parents=True, exist_ok=True)

CONFIG_FILE = STORE / "config.json"

CATALOG_FILE = STORE / "catalog.json"
CATALOG_URL = "https://models.dev/api.json"
_catalog_lock = threading.Lock()

# у этих провайдеров один ключ открывает сразу много моделей
AGGREGATORS = {
    "openrouter",
    "requesty",
    "vercel",
    "aihubmix",
    "kilo",
    "poe",
    "novita",
    "chutes",
    "hyperbolic",
    "together",
    "deepinfra",
    "groq",
    "cerebras",
    "nvidia",
    "fireworks-ai",
    "aimlapi",
    "edenai",
    "helicone",
    "llm7",
}


def catalog(force=False):
    """Провайдеры и модели из models.dev. Кэш на сутки, при сети — из кэша."""
    now = time.time()
    cached = None
    if CATALOG_FILE.exists():
        try:
            cached = json.loads(CATALOG_FILE.read_text(encoding="utf-8"))
            if not force and now - cached.get("_saved", 0) < 86400 and cached.get("providers"):
                return cached
        except Exception:
            cached = None
    with _catalog_lock:
        try:
            req = urllib.request.Request(CATALOG_URL, headers={"User-Agent": "ccweb"})
            raw = json.loads(urllib.request.urlopen(req, timeout=40).read())
        except Exception:
            return cached or {"_saved": 0, "providers": []}
        providers = []
        for pid, p in raw.items():
            api = (p.get("api") or "").rstrip("/")
            # без адреса API или с подстановкой (cloudflare) подключить нельзя
            if not api or "${" in api:
                continue
            models = []
            for m in (p.get("models") or {}).values():
                cost = m.get("cost") or {}
                models.append(
                    {
                        "id": m.get("id"),
                        "name": m.get("name") or m.get("id"),
                        "tools": bool(m.get("tool_call")),
                        "free": not (cost.get("input") or cost.get("output")),
                        "input": cost.get("input"),
                        "output": cost.get("output"),
                        "ctx": (m.get("limit") or {}).get("context"),
                    }
                )
            if not models:
                continue
            models.sort(key=lambda m: (not m["tools"], -len(m["name"]), m["name"].lower()))
            providers.append(
                {
                    "id": pid,
                    "name": p.get("name") or pid,
                    "base": api,
                    "env": (p.get("env") or [""])[0],
                    "doc": p.get("doc") or "",
                    "aggregator": pid in AGGREGATORS,
                    "models": models,
                }
            )
        providers.sort(key=lambda p: (not p["aggregator"], -len(p["models"]), p["name"].lower()))
        data = {"_saved": now, "providers": providers}
        try:
            CATALOG_FILE.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            os.chmod(CATALOG_FILE, 0o600)
        except Exception:
            pass
        return data


def catalog_search(query, tools_only=True, free_only=False, limit=40):
    data = catalog()
    q = (query or "").strip().lower()
    scored = []
    total_models = 0
    for p in data["providers"]:
        for m in p["models"]:
            total_models += 1
            if tools_only and not m["tools"]:
                continue
            if free_only and not m["free"]:
                continue
            score = 3
            if q:
                name = (m["name"] or "").lower()
                mid = (m["id"] or "").lower()
                pname = (p["name"] or "").lower()
                if name.startswith(q) or mid.startswith(q):
                    score = 0
                elif q in name or q in mid:
                    score = 1
                elif q in pname or q in p["id"]:
                    score = 2
                else:
                    continue
            scored.append(
                (
                    score,
                    0 if p["aggregator"] else 1,
                    {
                        "provider": p["name"],
                        "provider_id": p["id"],
                        "base": p["base"],
                        "env": p["env"],
                        "agg": p["aggregator"],
                        "model": m["id"],
                        "name": m["name"],
                        "tools": m["tools"],
                        "free": m["free"],
                        "input": m["input"],
                        "output": m["output"],
                        "ctx": m["ctx"],
                    },
                )
            )
    scored.sort(key=lambda x: (x[0], x[1], len(x[2]["name"] or "")))
    return {
        "results": [x[2] for x in scored[:limit]],
        "matches": len(scored),
        "models": total_models,
        "providers": len(data["providers"]),
    }


_saved = {}
if CONFIG_FILE.exists():
    try:
        _saved = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception:
        _saved = {}

API_BASE = os.environ.get("CCWEB_API_BASE", _saved.get("base") or "https://openrouter.ai/api/v1").rstrip("/")
API_KEY = os.environ.get("CCWEB_API_KEY", _saved.get("key") or "")
START_TIME = time.time()
MODEL = os.environ.get("CCWEB_MODEL", _saved.get("model") or "deepseek/deepseek-chat")
MOCK = os.environ.get("CCWEB_MOCK", "") == "1"
# id провайдера, выбранного в настройках
ACTIVE_ID = os.environ.get("CCWEB_PROVIDER", _saved.get("provider") or "")
PORT = int(os.environ.get("PORT") or os.environ.get("CCWEB_PORT", "8777"))
# на хостинге (Railway и т.п.) надо слушать 0.0.0.0, на телефоне — только localhost
HOST = os.environ.get("CCWEB_HOST") or ("0.0.0.0" if os.environ.get("PORT") else "127.0.0.1")
# если задан — без него в веб не пустит (для публичного адреса)
TOKEN = os.environ.get("CCWEB_TOKEN", "")
MAX_STEPS = int(os.environ.get("CCWEB_MAX_STEPS", "30"))
WORKDIR = Path(os.environ.get("CCWEB_WORKDIR", os.getcwd())).resolve()

# ─────────────────────────── API-ключи ccweb (срок действия) ───────────────────────────

KEYS_FILE = STORE / "api_keys.json"
PROVIDERS_FILE = STORE / "providers.json"


def _now_ms():
    return int(time.time() * 1000)


def load_api_keys():
    if not KEYS_FILE.exists():
        return []
    try:
        data = json.loads(KEYS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_api_keys(keys):
    KEYS_FILE.write_text(json.dumps(keys, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(KEYS_FILE, 0o600)
    except Exception:
        pass


def load_saved_providers():
    if not PROVIDERS_FILE.exists():
        return []
    try:
        data = json.loads(PROVIDERS_FILE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_saved_providers(items):
    PROVIDERS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(PROVIDERS_FILE, 0o600)
    except Exception:
        pass


def upsert_saved_provider(name, base, key, model):
    base = (base or "").rstrip("/")
    key = (key or "").strip()
    model = (model or "").strip()
    if not (base and key):
        return None
    items = load_saved_providers()
    # обновляем если уже есть такой base+model или base+key
    found = None
    for it in items:
        if (it.get("base") or "").rstrip("/") == base and (it.get("key") == key or it.get("model") == model):
            found = it
            break
    if found:
        found["name"] = name or found.get("name") or "свой ключ"
        found["base"] = base
        found["key"] = key
        found["model"] = model or found.get("model") or "default"
        found["updated_at"] = _now_ms()
        save_saved_providers(items)
        return found
    item = {
        "id": "user-" + uuid.uuid4().hex[:10],
        "name": name or "свой ключ",
        "base": base,
        "key": key,
        "model": model or "default",
        "created_at": _now_ms(),
        "updated_at": _now_ms(),
    }
    items.append(item)
    save_saved_providers(items)
    return item


def saved_provider_sources():
    out = []
    for it in load_saved_providers():
        base = (it.get("base") or "").rstrip("/")
        key = it.get("key") or ""
        if not (base and key):
            continue
        out.append({
            "id": it.get("id") or ("user-" + uuid.uuid4().hex[:8]),
            "name": it.get("name") or "свой ключ",
            "base": base,
            "endpoint": base + "/chat/completions",
            "key": key,
            "models": [it.get("model") or "default"],
            "model": it.get("model") or "default",
            "keyless": False,
            "user_saved": True,
        })
    return out


def key_not_expired(item, now=None):
    now = _now_ms() if now is None else now
    exp = item.get("expires_at")
    return exp is None or int(exp) > now


def issue_api_key(name, days):
    """days: 7, 90, None/'never' -> бессрочно."""
    now = _now_ms()
    if days in (None, "", "never", 0, "0"):
        expires_at = None
        days_val = None
    else:
        days_val = int(days)
        expires_at = now + days_val * 24 * 60 * 60 * 1000
    item = {
        "id": uuid.uuid4().hex[:12],
        "name": (name or "ключ").strip()[:60] or "ключ",
        "key": "ccw_" + uuid.uuid4().hex + uuid.uuid4().hex[:8],
        "created_at": now,
        "expires_at": expires_at,
        "days": days_val,
    }
    keys = load_api_keys()
    keys.append(item)
    save_api_keys(keys)
    return item


def match_api_key(token):
    if not token:
        return None
    now = _now_ms()
    for item in load_api_keys():
        if item.get("key") == token and key_not_expired(item, now):
            return item
    return None


def public_key(item, now=None):
    now = _now_ms() if now is None else now
    exp = item.get("expires_at")
    if exp is None:
        status = "active"
        left = None
    elif int(exp) > now:
        status = "active"
        left = max(0, int((int(exp) - now) / 1000))
    else:
        status = "expired"
        left = 0
    k = item.get("key") or ""
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "preview": (k[:8] + "…" + k[-4:]) if len(k) > 12 else "***",
        "created_at": item.get("created_at"),
        "expires_at": exp,
        "days": item.get("days"),
        "status": status,
        "expires_in_seconds": left,
    }

MAX_TOOL_OUTPUT = 30_000
MAX_READ_LINES = 2000
BASH_TIMEOUT = 120

SYSTEM_PROMPT = """Ты — ccweb, помощник и агент-программист в папке проекта пользователя.

Можно просто общаться и отвечать на вопросы. Когда нужна работа с проектом — действуй сам: читай файлы, правь точечно (edit), запускай команды, проверяй результат.
Не выдумывай содержимое файлов. Ошибки читай целиком и чини причину.
Отвечай понятно и на языке пользователя. Если менял файлы — в конце скажи что сделано и как проверить."""

# ─────────────────────────── инструменты ───────────────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "bash",
            "description": "Выполнить команду в shell внутри папки проекта. Используй для сборки, тестов, git, установки пакетов.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string", "description": "Команда целиком"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read",
            "description": "Прочитать файл или список файлов в папке. Возвращает текст с номерами строк.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Путь относительно папки проекта"},
                    "offset": {"type": "integer", "description": "С какой строки начать (с 1)"},
                    "limit": {"type": "integer", "description": "Сколько строк (по умолчанию 2000)"},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write",
            "description": "Создать файл или перезаписать его целиком. Для правок существующих файлов используй edit.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "edit",
            "description": "Заменить точный фрагмент в файле. old должен встречаться ровно один раз.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "old": {"type": "string", "description": "Точный текст, который надо найти"},
                    "new": {"type": "string", "description": "На что заменить"},
                },
                "required": ["path", "old", "new"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "grep",
            "description": "Найти строки по регулярному выражению в файлах проекта.",
            "parameters": {
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string", "description": "Папка или файл, по умолчанию вся папка проекта"},
                },
                "required": ["pattern"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "glob",
            "description": "Найти файлы по маске, например **/*.py",
            "parameters": {
                "type": "object",
                "properties": {"pattern": {"type": "string"}},
                "required": ["pattern"],
            },
        },
    },
]

SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "dist", "build", ".next"}


SANDBOX = os.environ.get("CCWEB_SANDBOX", "0") == "1"  # 1 = ограничить папкой проекта


def safe_path(raw: str) -> Path:
    p = (WORKDIR / raw).resolve() if not os.path.isabs(raw) else Path(raw).resolve()
    if SANDBOX and WORKDIR not in p.parents and p != WORKDIR:
        skills_root = SKILLS_DIR.resolve()
        if not (p == skills_root or skills_root in p.parents):
            raise ValueError(f"путь вне папки проекта: {raw}")
    return p


def truncate(text: str, limit: int = MAX_TOOL_OUTPUT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... обрезано, всего {len(text)} символов"


def tool_env():
    """Окружение для команд агента без ключей/токенов самого ccweb."""
    env = dict(os.environ)
    for k in ("CCWEB_API_KEY", "CCWEB_TOKEN"):
        env.pop(k, None)
    return env


def tool_bash(args, on_event):
    cmd = args.get("command", "")
    on_event({"type": "log", "text": f"$ {cmd}"})
    try:
        proc = subprocess.run(
            cmd, shell=True, cwd=str(WORKDIR), capture_output=True, text=True, timeout=BASH_TIMEOUT, env=tool_env()
        )
        out = proc.stdout or ""
        err = proc.stderr or ""
        body = out
        if err:
            body += ("\n" if body else "") + "stderr:\n" + err
        body = body.strip() or "(пустой вывод)"
        if proc.returncode != 0:
            body = f"exit {proc.returncode}\n{body}"
        return truncate(body)
    except subprocess.TimeoutExpired:
        return f"команда не завершилась за {BASH_TIMEOUT} секунд"
    except Exception as e:
        return f"ошибка запуска: {e}"


def tool_read(args, on_event):
    path = safe_path(args.get("path", ""))
    if not path.exists():
        return f"нет такого файла: {args.get('path')}"
    if path.is_dir():
        entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        lines = [f"{'[dir] ' if e.is_dir() else ''}{e.name}" for e in entries[:500]]
        return "\n".join(lines) or "(пустая папка)"
    offset = max(1, int(args.get("offset") or 1))
    limit = min(MAX_READ_LINES, int(args.get("limit") or MAX_READ_LINES))
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"не удалось прочитать: {e}"
    all_lines = text.splitlines()
    chunk = all_lines[offset - 1 : offset - 1 + limit]
    numbered = "\n".join(f"{offset + i:>6}: {line}" for i, line in enumerate(chunk))
    tail = ""
    if offset - 1 + limit < len(all_lines):
        tail = f"\n... всего строк {len(all_lines)}, дальше читай с offset={offset + limit}"
    return numbered + tail or "(пустой файл)"


def tool_write(args, on_event):
    path = safe_path(args.get("path", ""))
    path.parent.mkdir(parents=True, exist_ok=True)
    content = args.get("content", "")
    path.write_text(content, encoding="utf-8")
    return f"записано {len(content)} символов в {path.relative_to(WORKDIR)}"


def tool_edit(args, on_event):
    path = safe_path(args.get("path", ""))
    if not path.exists():
        return f"нет такого файла: {args.get('path')}"
    text = path.read_text(encoding="utf-8")
    old, new = args.get("old", ""), args.get("new", "")
    if not old:
        return "old пустой, нечего заменять"
    count = text.count(old)
    if count == 0:
        norm_text, norm_old = normalize(text), normalize(old)
        if norm_old and norm_old in norm_text:
            return "фрагмент найден, но отличается кавычками/пробелами. Перечитай файл и скопируй текст точно."
        return "фрагмент не найден. Перечитай файл и возьми текст оттуда."
    if count > 1:
        return f"фрагмент встречается {count} раз. Добавь больше контекста, чтобы он был уникальным."
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    return f"заменено в {path.relative_to(WORKDIR)}"


def normalize(s: str) -> str:
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u00a0", " ")
    return re.sub(r"[ \t]+", " ", s)


def tool_grep(args, on_event):
    pattern = args.get("pattern", "")
    try:
        rx = re.compile(pattern)
    except re.error as e:
        return f"плохое регулярное выражение: {e}"
    base = safe_path(args["path"]) if args.get("path") else WORKDIR
    hits = []
    files = [base] if base.is_file() else walk(base)
    for f in files:
        try:
            if f.stat().st_size > 2_000_000:
                continue
            for i, line in enumerate(f.read_text(encoding="utf-8", errors="ignore").splitlines(), 1):
                if rx.search(line):
                    hits.append(f"{f.relative_to(WORKDIR) if WORKDIR in f.parents else f}:{i}: {line[:200]}")
                    if len(hits) >= 200:
                        return "\n".join(hits) + "\n... ещё много совпадений"
        except Exception:
            continue
    return "\n".join(hits) or "(ничего не найдено)"


def tool_glob(args, on_event):
    pattern = args.get("pattern", "*")
    found = [str(p.relative_to(WORKDIR)) for p in WORKDIR.glob(pattern) if p.is_file()]
    if not found:
        return "(ничего не найдено)"
    return "\n".join(sorted(found)[:500])


def walk(base: Path):
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


HANDLERS = {
    "bash": tool_bash,
    "read": tool_read,
    "write": tool_write,
    "edit": tool_edit,
    "grep": tool_grep,
    "glob": tool_glob,
}


# ─────────────────────────── ключи на телефоне ───────────────────────────

# запасные бесплатные провайдеры (движок для ccweb auto)
KEYLESS = [
    {
        "id": "ccweb-engine",
        "name": "ccweb engine",
        "endpoint": "https://text.pollinations.ai/openai",
        "key": "",
        "models": ["openai", "openai-fast"],
        "keyless": True,
    },
]


_POLLINATIONS_MODELS_CACHE = {"at": 0, "models": []}


def pollinations_models():
    now = time.time()
    if _POLLINATIONS_MODELS_CACHE["models"] and now - _POLLINATIONS_MODELS_CACHE["at"] < 300:
        return list(_POLLINATIONS_MODELS_CACHE["models"])
    try:
        req = urllib.request.Request(
            "https://text.pollinations.ai/models",
            headers={"User-Agent": "ccweb/1.0", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode())
        items = data if isinstance(data, list) else []
        models = []
        # предпочитаем рабочие алиасы (openai/openai-fast), затем остальные
        for item in items:
            if not isinstance(item, dict):
                continue
            tier = (item.get("tier") or "").lower()
            if tier and tier not in ("anonymous", "free", "seed"):
                continue
            inp = item.get("input_modalities") or ["text"]
            if "text" not in inp:
                continue
            aliases = [a for a in (item.get("aliases") or []) if isinstance(a, str)]
            name = item.get("name")
            # "openai" — самый совместимый алиас, каноническое имя — запасной вариант
            for a in ("openai", "openai-fast"):
                if a in aliases or a == name:
                    if a not in models:
                        models.append(a)
            for a in aliases:
                if a not in models and a not in ("gpt-oss",):
                    models.append(a)
            if isinstance(name, str) and name not in models:
                models.append(name)
        if not models:
            # если фильтр слишком строгий, возьмём любые текстовые
            for item in items:
                name = item.get("name") if isinstance(item, dict) else None
                if name and name not in models:
                    models.append(name)
        if models:
            _POLLINATIONS_MODELS_CACHE["at"] = now
            _POLLINATIONS_MODELS_CACHE["models"] = models
        return models or ["openai", "openai-fast"]
    except Exception:
        return list(_POLLINATIONS_MODELS_CACHE["models"]) or ["openai", "openai-fast"]


def discover():
    """Авто-найденные ключи на устройстве (сейчас отключено)."""
    return []


def all_sources():
    items = []
    # сохранённые пользователем ключи от нейросетей
    items.extend(saved_provider_sources())
    cs = custom_source()
    if cs and not any(x.get("key") == cs.get("key") and x.get("base") == cs.get("base") for x in items):
        items.append(cs)
    items.extend(discover())
    items.extend(KEYLESS)
    return items


def find_source(source_id):
    if source_id == "ccweb":
        return {"id": "ccweb", "name": "ccweb (авто)", "base": "", "endpoint": "", "key": "", "models": ["auto"], "keyless": True, "builtin": True}
    if source_id == "custom":
        return custom_source()
    for item in all_sources():
        if item["id"] == source_id:
            return item
    return None


def custom_source():
    if API_KEY and API_BASE:
        return {
            "id": "custom",
            "name": "своя модель",
            "endpoint": f"{API_BASE}/chat/completions",
            "key": API_KEY,
            "models": [MODEL],
            "model": MODEL,
            "base": API_BASE,
            "keyless": False,
        }
    return None


def provider_chain():
    """Порядок попыток: выбранный, сохранённые ключи, свой ключ, потом бесплатные."""
    chain = []
    seen = set()

    def add(item):
        if not item or item.get("builtin"):
            return
        sig = (item.get("endpoint") or item.get("base") or "", item.get("key") or "", item.get("id") or "")
        # не добавляем дубликат того же ключа/эндпоинта
        for x in chain:
            if (x.get("endpoint") or x.get("base") or "", x.get("key") or "") == (sig[0], sig[1]) and sig[1]:
                return
        if item["id"] not in seen:
            seen.add(item["id"])
            chain.append(item)

    selected = find_source(ACTIVE_ID)
    if not selected and ACTIVE_ID == "custom":
        selected = custom_source()
    add(selected)
    # сохранённые пользователем ключи от нейросетей
    for item in saved_provider_sources():
        add(item)
    # найденные на устройстве
    for item in discover():
        add(item)
    # свой ключ, который человек ввёл вручную
    add(custom_source())
    # потом бесплатные без ключа
    for item in KEYLESS:
        add(item)
    return chain


# ─────────────────────────── модель ───────────────────────────


def short_error(body):
    try:
        d = json.loads(body)
        for key in ("error", "message"):
            v = d.get(key)
            if isinstance(v, dict):
                v = v.get("message") or v
            if isinstance(v, str):
                return v[:220]
    except Exception:
        pass
    return (body or "").strip()[:220] or "пусто"


# сколько секунд осталось до следующей попытки у каждого провайдера
LIMITS = {}


def human_eta(seconds):
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} с"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} мин"
    return f"{minutes // 60} ч {minutes % 60} мин"


def wait_seconds(e, body):
    """Сколько провайдер просит подождать. None — ждать бессмысленно."""
    header = (e.headers or {}).get("Retry-After") if getattr(e, "headers", None) else None
    if header:
        try:
            return float(header)
        except ValueError:
            pass
    if e.code not in (402, 429, 503):
        return None
    m = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:seconds|secs|сек)", body or "", re.I)
    if m:
        return float(m.group(1).replace(",", ".")) + 1
    low = (body or "").lower()
    if "free_limit" in low or "free limit" in low or "rate limit" in low:
        return 46
    return None


def _plain_messages(messages):
    """Убирает tool-вызовы из истории (для провайдеров без нормальной поддержки tools)."""
    out = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            content = str(m.get("content") or "")
            out.append({"role": "user", "content": f"[результат инструмента]\n{content[:2000]}"})
            continue
        if role == "assistant" and m.get("tool_calls"):
            text = m.get("content") or ""
            names = ", ".join((tc.get("function") or {}).get("name", "?") for tc in (m.get("tool_calls") or []))
            out.append({"role": "assistant", "content": (text + f"\n[вызваны инструменты: {names}]").strip()})
            continue
        # оставляем только простые поля
        clean = {"role": role, "content": m.get("content") or ""}
        if role == "system":
            clean = {"role": "system", "content": m.get("content") or ""}
        out.append(clean)
    return out


def _shrink_messages(messages, limit_chars=12000):
    """Сжимает историю для бесплатных провайдеров с лимитом prompt."""
    sys = [m for m in messages if m.get("role") == "system"][:1]
    rest = [m for m in messages if m.get("role") != "system"]
    kept = []
    total = sum(len(json.dumps(m, ensure_ascii=False)) for m in sys)
    for m in reversed(rest):
        s = json.dumps(m, ensure_ascii=False)
        if len(s) > 4000:
            m = dict(m)
            if isinstance(m.get("content"), str):
                m["content"] = m["content"][:3000] + "\n...(обрезано)"
            s = json.dumps(m, ensure_ascii=False)
        if kept and total + len(s) > limit_chars:
            continue
        kept.append(m)
        total += len(s)
    kept.reverse()
    return sys + kept


def request_model(p, messages, model_override=None):
    model = model_override or p.get("model") or (p.get("models") or ["openai", "openai-fast"])[0]
    full_messages = [{"role": "system", "content": system_prompt()}] + messages
    payload = {
        "model": model,
        "messages": full_messages,
        "tools": TOOLS,
    }
    headers = {
        "Content-Type": "application/json",
        # многие шлюзы режут запросы без браузерного UA
        "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36",
        "HTTP-Referer": "http://localhost",
        "X-Title": "ccweb",
    }
    if p.get("key"):
        headers["Authorization"] = f"Bearer {p['key']}"

    def _post(pl):
        req = urllib.request.Request(p["endpoint"], data=json.dumps(pl).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=180) as resp:
            return json.loads(resp.read().decode())

    def _is_too_long(code, body):
        b = (body or "").lower()
        return code == 413 or "too long" in b or "prompt too" in b

    def _is_tool_error(code, body):
        b = (body or "").lower()
        return code == 400 and ("tool" in b or "function call" in b or "tool_calls" in b)

    try:
        data = _post(payload)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")[:800]
        if _is_too_long(e.code, body):
            compact = dict(payload)
            compact["messages"] = _shrink_messages(full_messages, 10000)
            try:
                data = _post(compact)
            except urllib.error.HTTPError as e2:
                body2 = e2.read().decode(errors="replace")[:800]
                if _is_too_long(e2.code, body2) or _is_tool_error(e2.code, body2):
                    compact.pop("tools", None)
                    compact["messages"] = _shrink_messages(_plain_messages(full_messages), 6000)
                    data = _post(compact)
                else:
                    raise urllib.error.HTTPError(e2.url, e2.code, e2.reason, e2.headers, io.BytesIO(body2.encode("utf-8", errors="replace")))
        elif _is_tool_error(e.code, body):
            compact = dict(payload)
            compact.pop("tools", None)
            compact["messages"] = _shrink_messages(_plain_messages(full_messages), 10000)
            data = _post(compact)
        else:
            raise urllib.error.HTTPError(e.url, e.code, e.reason, e.headers, io.BytesIO(body.encode("utf-8", errors="replace")))

    msg = data["choices"][0]["message"]
    msg.setdefault("role", "assistant")
    return msg


def request_proxy(p, payload, model_override=None):
    """Один запрос к провайдеру в режиме OpenAI-совместимого прокси."""
    model = model_override or p.get("model") or p["models"][0]
    body = dict(payload)
    body["model"] = model
    body.pop("stream", None)  # пока отвечаем одним ответом
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/140.0 Mobile Safari/537.36",
        "HTTP-Referer": "http://localhost",
        "X-Title": "ccweb",
    }
    if p.get("key"):
        headers["Authorization"] = f"Bearer {p['key']}"
    req = urllib.request.Request(p["endpoint"], data=json.dumps(body).encode(), headers=headers)
    with urllib.request.urlopen(req, timeout=180) as resp:
        data = json.loads(resp.read().decode())
    # отмечаем, кто реально ответил
    data.setdefault("ccweb_provider", p.get("name"))
    data.setdefault("ccweb_model", model)
    return data


def proxy_chat(payload):
    """Свой API: один ключ ccweb -> цепочка провайдеров с фоллбеком."""
    if MOCK:
        text = mock_model(payload.get("messages") or []).get("content") or "ok"
        return {
            "id": f"ccweb-{uuid.uuid4().hex[:12]}",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
            "ccweb_provider": "mock",
        }

    want_model = (payload.get("model") or "").strip()
    # "auto"/"ccweb" — пусть выберет цепочка
    model_override = None if want_model in ("", "auto", "ccweb", "default") else want_model

    def _is_invalid_model(code, body):
        b = (body or "").lower()
        return code == 400 and ("invalid model" in b or "model not found" in b or "unknown model" in b or "no such model" in b)

    problems = []
    now = time.time()
    for p in provider_chain():
        until = LIMITS.get(p["id"], 0)
        if until > now:
            problems.append(f"{p['name']}: лимит, ещё {human_eta(until - now)}")
            continue
        models = [model_override] if model_override else []
        if not models:
            base_model = p.get("model") or (p.get("models") or ["openai", "openai-fast"])[0]
            models.append(base_model)
            extra = list(p.get("models") or [])
            if p.get("id") == "ccweb-engine" or "text.pollinations.ai" in (p.get("endpoint") or ""):
                extra = pollinations_models() + extra
            for m in extra:
                if m and m not in models:
                    models.append(m)
        provider_failed = False
        for mi, model in enumerate(models):
            invalid_model = False
            for _attempt in range(3):
                try:
                    return request_proxy(p, payload, model_override=model)
                except urllib.error.HTTPError as e:
                    body = e.read().decode(errors="replace")[:600]
                    if _is_invalid_model(e.code, body):
                        if mi + 1 < len(models):
                            problems.append(f"{p['name']}: модель {model} недоступна, пробую {models[mi+1]}")
                            invalid_model = True
                            break
                        if _attempt < 2:
                            time.sleep(2)
                            continue
                        problems.append(f"{p['name']}: API {e.code} — {short_error(body)}")
                        provider_failed = True
                        break
                    wait = wait_seconds(e, body)
                    if wait and wait <= 90:
                        time.sleep(wait + 1)
                        continue
                    if wait:
                        LIMITS[p["id"]] = time.time() + wait
                        problems.append(f"{p['name']}: лимит, ещё {human_eta(wait)}")
                    else:
                        problems.append(f"{p['name']}: API {e.code} — {short_error(body)}")
                    provider_failed = True
                    break
                except Exception as e:
                    problems.append(f"{p['name']}: {type(e).__name__} — {e}")
                    provider_failed = True
                    break
            if invalid_model:
                continue
            if provider_failed:
                break
    raise RuntimeError("не удалось получить ответ ни от одного провайдера:\n" + "\n".join(problems))


def call_model(messages, emit=None):
    if MOCK:
        return mock_model(messages)

    def _is_invalid_model(code, body):
        b = (body or "").lower()
        return code == 400 and ("invalid model" in b or "model not found" in b or "unknown model" in b or "no such model" in b)

    problems = []
    now = time.time()
    for p in provider_chain():
        until = LIMITS.get(p["id"], 0)
        if until > now:
            problems.append(f"{p['name']}: лимит, ещё {human_eta(until - now)}")
            continue
        models = []
        base_model = p.get("model") or (p.get("models") or ["openai", "openai-fast"])[0]
        models.append(base_model)
        extra = list(p.get("models") or [])
        # для встроенного pollinations движка подтягиваем актуальные модели
        if p.get("id") == "ccweb-engine" or "text.pollinations.ai" in (p.get("endpoint") or ""):
            extra = pollinations_models() + extra
        for m in extra:
            if m and m not in models:
                models.append(m)
        provider_failed = False
        for mi, model in enumerate(models):
            invalid_model = False
            for _attempt in range(3):
                try:
                    return request_model(p, messages, model_override=model)
                except urllib.error.HTTPError as e:
                    body = e.read().decode(errors="replace")[:600]
                    if _is_invalid_model(e.code, body):
                        if mi + 1 < len(models):
                            problems.append(f"{p['name']}: модель {model} недоступна, пробую {models[mi+1]}")
                            invalid_model = True
                            break
                        if _attempt < 2:
                            time.sleep(2)
                            continue
                        problems.append(f"{p['name']}: API {e.code} — {short_error(body)}")
                        provider_failed = True
                        break
                    wait = wait_seconds(e, body)
                    if wait and wait <= 90:
                        if emit:
                            emit({"type": "status", "text": f"{p['name']}: лимит, жду {human_eta(wait)}"})
                        time.sleep(wait + 1)
                        continue
                    if wait:
                        LIMITS[p["id"]] = time.time() + wait
                        problems.append(f"{p['name']}: лимит, ещё {human_eta(wait)}")
                    else:
                        problems.append(f"{p['name']}: API {e.code} — {short_error(body)}")
                    provider_failed = True
                    break
                except Exception as e:
                    problems.append(f"{p['name']}: {type(e).__name__} — {e}")
                    provider_failed = True
                    break
            if invalid_model:
                continue
            if provider_failed:
                break
        # if we exhausted models without returning, move to next provider
    raise RuntimeError("не удалось получить ответ ни от одного провайдера:\n" + "\n".join(problems))


def mock_model(messages):
    """Оффлайн-режим: без ключа, чтобы проверить, что цикл и инструменты работают."""
    last = messages[-1]
    if last.get("role") == "tool":
        return {"role": "assistant", "content": "Готово. Команда выполнена, вывод выше."}
    text = last.get("content") or ""
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "mock-" + uuid.uuid4().hex[:6],
                "type": "function",
                "function": {"name": "bash", "arguments": json.dumps({"command": f"echo mock: {text[:60]}"})},
            }
        ],
    }


# ─────────────────────────── сессии ───────────────────────────


class Session:
    def __init__(self, sid):
        self.id = sid
        self.messages = []
        self.stop = False
        self.lock = threading.Lock()

    @staticmethod
    def load(sid):
        s = Session(sid)
        f = SESSIONS / f"{sid}.json"
        if f.exists():
            s.messages = json.loads(f.read_text(encoding="utf-8")).get("messages", [])
        return s

    def save(self):
        (SESSIONS / f"{self.id}.json").write_text(
            json.dumps({"id": self.id, "messages": self.messages}, ensure_ascii=False), encoding="utf-8"
        )


SESSIONS_CACHE = {}
CACHE_LOCK = threading.Lock()


def get_session(sid):
    with CACHE_LOCK:
        if sid not in SESSIONS_CACHE:
            SESSIONS_CACHE[sid] = Session.load(sid)
        return SESSIONS_CACHE[sid]


# ─────────────────────────── скиллы (.skill) ───────────────────────────

MAX_SKILL_UPLOAD = 20 * 1024 * 1024
MAX_SKILL_EXTRACT = 50 * 1024 * 1024
MAX_SKILL_FILES = 1000
_SKILL_SLUG_RE = re.compile(r"[^\w.-]+", re.UNICODE)


def _skill_md(folder: Path):
    for name in ("SKILL.md", "skill.md", "Skill.md"):
        p = folder / name
        if p.is_file():
            return p
    return None


def _parse_frontmatter(text: str):
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    meta = {}
    if lines and lines[0].strip() == "---":
        end = None
        for i in range(1, min(len(lines), 300)):
            if lines[i].strip() == "---":
                end = i
                break
        if end is not None:
            for line in lines[1:end]:
                if ":" in line and not line.startswith((" ", "\t")):
                    k, v = line.split(":", 1)
                    k = k.strip().lower()
                    v = v.strip()
                    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
                        v = v[1:-1]
                    meta[k] = v
    return meta


def _skill_info(folder: Path):
    md = _skill_md(folder)
    if not md:
        return None
    try:
        text = md.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return None
    meta = _parse_frontmatter(text)
    files = 0
    for _p in folder.rglob("*"):
        if _p.is_file():
            files += 1
    return {
        "id": folder.name,
        "name": (meta.get("name") or folder.name).strip() or folder.name,
        "description": (meta.get("description") or "").strip(),
        "files": files,
    }


def list_skills():
    out = []
    try:
        dirs = sorted(SKILLS_DIR.iterdir(), key=lambda p: p.name.lower())
    except Exception:
        return out
    for d in dirs:
        if d.is_dir() and not d.name.startswith("ccweb-skill-"):
            info = _skill_info(d)
            if info:
                out.append(info)
    return out


def _skill_slug(raw: str) -> str:
    s = (raw or "skill").strip()
    if s.lower().endswith(".skill"):
        s = s[:-6]
    s = _SKILL_SLUG_RE.sub("-", s).strip(".-").lower()
    return s[:64] or ("skill-" + uuid.uuid4().hex[:8])


def _extract_skill_zip(data: bytes, dest: Path):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        files = []
        for info in infos:
            if info.is_dir():
                continue
            name = (info.filename or "").replace("\\", "/")
            if not name or name.startswith("/") or any(seg == ".." for seg in name.split("/")):
                raise ValueError("небезопасный путь внутри архива")
            # пропускаем симлинки
            if (info.external_attr >> 16) & 0o170000 == 0o120000:
                continue
            files.append((info, name))

        # ищем SKILL.md (в корне или внутри одной папки)
        root = None
        candidates = []
        for info, name in files:
            low = name.lower()
            if low == "skill.md" or low.endswith("/skill.md"):
                candidates.append(name[: len(name) - len("skill.md")])
        if not candidates:
            raise ValueError("в архиве нет SKILL.md")
        candidates.sort(key=len)
        root = candidates[0]

        chosen = []
        total = 0
        for info, name in files:
            if root and not name.startswith(root):
                continue
            rel = name[len(root):] if root else name
            rel = rel.lstrip("/")
            if not rel:
                continue
            parts = rel.split("/")
            if any(p in ("", ".", "..") for p in parts):
                continue
            total += max(0, int(info.file_size or 0))
            if total > MAX_SKILL_EXTRACT:
                raise ValueError("архив слишком большой после распаковки")
            if len(chosen) >= MAX_SKILL_FILES:
                raise ValueError("слишком много файлов в архиве")
            chosen.append((info, rel))

        if not any(rel.lower() == "skill.md" for _info, rel in chosen):
            raise ValueError("в архиве нет SKILL.md")

        dest_resolved = dest.resolve()
        for info, rel in chosen:
            target = (dest / rel).resolve()
            if dest_resolved not in target.parents:
                raise ValueError("небезопасный путь внутри архива")
            target.parent.mkdir(parents=True, exist_ok=True)
            with z.open(info) as src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)

        # приводим имя к SKILL.md
        md = _skill_md(dest)
        if md and md.name != "SKILL.md":
            md.rename(dest / "SKILL.md")


def install_skill(data: bytes, filename: str = "skill.skill"):
    if not data:
        raise ValueError("пустой файл")
    if len(data) > MAX_SKILL_UPLOAD:
        raise ValueError("файл слишком большой (максимум 20 МБ)")
    tmp = Path(tempfile.mkdtemp(prefix="ccweb-skill-", dir=str(STORE)))
    try:
        if zipfile.is_zipfile(io.BytesIO(data)):
            _extract_skill_zip(data, tmp)
        else:
            try:
                text = data.decode("utf-8")
            except UnicodeDecodeError:
                raise ValueError("файл не похож на .skill (нужен zip с SKILL.md или markdown)")
            (tmp / "SKILL.md").write_text(text, encoding="utf-8")
        md = _skill_md(tmp)
        if not md:
            raise ValueError("нет SKILL.md")
        meta = _parse_frontmatter(md.read_text(encoding="utf-8", errors="replace"))
        base = (filename or "").replace("\\", "/").split("/")[-1]
        if base.lower().endswith(".skill"):
            base = base[:-6]
        raw_name = meta.get("name") or base or "skill"
        slug = _skill_slug(raw_name)
        target = SKILLS_DIR / slug
        if target.exists():
            shutil.rmtree(target)
        tmp.rename(target)
        info = _skill_info(target)
        if not info:
            raise ValueError("не удалось установить скилл")
        return info
    except Exception:
        if tmp.exists():
            shutil.rmtree(tmp, ignore_errors=True)
        raise


def delete_skill(skill_id: str) -> bool:
    sid = (skill_id or "").strip()
    if not sid or sid in (".", "..") or "/" in sid or "\\" in sid or sid.startswith("ccweb-skill-"):
        return False
    target = (SKILLS_DIR / sid).resolve()
    if target.parent != SKILLS_DIR.resolve() or not target.is_dir():
        return False
    shutil.rmtree(target, ignore_errors=True)
    return True


def system_prompt():
    base = SYSTEM_PROMPT
    skills = list_skills()
    if not skills:
        return base
    lines = [
        "",
        "",
        "Установленные скиллы — это инструкции/навыки пользователя. Если задача подходит под скилл, сначала прочитай его SKILL.md через read и следуй инструкциям из него:",
    ]
    for s in skills:
        md = SKILLS_DIR / s["id"] / "SKILL.md"
        desc = s.get("description") or "(без описания)"
        lines.append(f"- {s['name']}: {desc} — файл: {md}")
    return base + "\n".join(lines)


# ─────────────────────────── цикл агента ───────────────────────────


def agent_loop(session, user_text, emit):
    with session.lock:
        session.stop = False
        session.messages.append({"role": "user", "content": user_text})
        try:
            for step in range(MAX_STEPS):
                if session.stop:
                    emit({"type": "done", "text": "остановлено"})
                    return
                emit({"type": "status", "text": "думаю"})
                try:
                    msg = call_model(session.messages, emit)
                except urllib.error.HTTPError as e:
                    body = e.read().decode()[:800]
                    hint = {
                        401: "ключ не подошёл",
                        402: "на счету провайдера нет средств",
                        403: "доступ запрещён (проверь ключ или регион)",
                        404: "такой модели нет — проверь имя модели",
                        429: "лимит запросов исчерпан, попробуй другую модель или позже",
                    }.get(e.code, "")
                    emit({"type": "error", "text": f"API {e.code}{' — ' + hint if hint else ''}\n{body}"})
                    return
                except Exception as e:
                    emit({"type": "error", "text": f"{type(e).__name__}: {e}"})
                    return

                session.messages.append(msg)
                calls = msg.get("tool_calls") or []
                if msg.get("content"):
                    emit({"type": "text", "text": msg["content"]})
                if not calls:
                    session.save()
                    emit({"type": "done"})
                    return

                for call in calls:
                    fn = call.get("function", {})
                    name = fn.get("name", "")
                    try:
                        args = json.loads(fn.get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    emit({"type": "tool", "name": name, "args": args})
                    handler = HANDLERS.get(name)
                    result = handler(args, emit) if handler else f"неизвестный инструмент: {name}"
                    emit({"type": "tool_result", "name": name, "text": str(result)[:4000]})
                    session.messages.append({"role": "tool", "tool_call_id": call.get("id"), "content": str(result)})

            emit({"type": "error", "text": f"лимит шагов ({MAX_STEPS}) — похоже, агент зациклился"})
        finally:
            session.save()


# ─────────────────────────── HTTP ───────────────────────────


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

    def _bearer(self):
        auth = self.headers.get("Authorization") or ""
        if auth.startswith("Bearer "):
            return auth[7:].strip()
        return ""

    def authorized(self):
        """Защита: мастер CCWEB_TOKEN или выданный API-ключ (с проверкой срока)."""
        # локальный режим без мастер-токена — открыто (ключи всё равно можно использовать)
        if not TOKEN:
            return True
        bearer = self._bearer()
        cookie = self.headers.get("Cookie") or ""
        # мастер-токен
        if f"ccweb_token={TOKEN}" in cookie:
            return True
        if f"t={TOKEN}" in (self.path or ""):
            return True
        if bearer == TOKEN:
            return True
        # выданный API-ключ
        if bearer and match_api_key(bearer):
            return True
        m = re.search(r'(?:^|[?&; ])(?:t|ccweb_token)=([^&; ]+)', (self.path or "") + " " + cookie)
        if m and match_api_key(m.group(1)):
            return True
        return False

    def deny(self):
        page = (
            "<!doctype html><meta charset='utf-8'><title>ccweb</title>"
            "<body style='font-family:system-ui;padding:40px;background:#141218;color:#e6e0e9'>"
            "<h1>ccweb</h1><p>Нужен ключ доступа: открой адрес с <code>?t=КЛЮЧ</code>.</p></body>"
        ).encode()
        self.send_response(401)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        try:
            self.wfile.write(page)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def status_page(self):
        s = status_payload()
        rows = []
        for p in s["providers"]:
            ok = p["status"] == "ready"
            color = "#7bd88f" if ok else "#f2b8b5"
            label = "работает" if ok else f"лимит ({p['retry_human']})"
            models = ", ".join(p.get("models") or []) or "—"
            rows.append(
                f"<tr><td><span style='color:{color};font-weight:600'>●</span> {html.escape(p['name'])}</td>"
                f"<td>{label}</td><td style='color:#cac4d0'>{html.escape(models)}</td></tr>"
            )
        k = s["keys"]
        page = f"""<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>ccweb · статус</title>
<body style='font-family:system-ui;margin:0;background:#141218;color:#e6e0e9'>
<div style='max-width:900px;margin:0 auto;padding:28px 18px'>
  <h1 style='margin:0 0 6px;font-size:28px'>ccweb статус</h1>
  <p style='margin:0 0 22px;color:#cac4d0'>Провайдер: <b style='color:#e6e0e9'>{html.escape(str(s['provider']))}</b> · Папка: {html.escape(s['workdir'])}</p>
  <div style='display:flex;gap:12px;flex-wrap:wrap;margin:0 0 20px'>
    <div style='background:#211f26;padding:14px 16px;border-radius:16px;min-width:140px'><div style='color:#cac4d0;font-size:13px'>API-ключи</div><div style='font-size:22px'>{k['active']} активных</div><div style='color:#cac4d0;font-size:13px'>{k['expired']} истекло · {k['total']} всего</div></div>
    <div style='background:#211f26;padding:14px 16px;border-radius:16px;min-width:140px'><div style='color:#cac4d0;font-size:13px'>Провайдеры</div><div style='font-size:22px'>{sum(1 for p in s['providers'] if p['status']=='ready')} готовы</div><div style='color:#cac4d0;font-size:13px'>{sum(1 for p in s['providers'] if p['status']!='ready')} на лимите</div></div>
  </div>
  <div style='background:#211f26;border-radius:20px;overflow:hidden'>
    <table style='width:100%;border-collapse:collapse'>
      <thead><tr style='text-align:left;color:#cac4d0;font-size:13px'><th style='padding:14px 16px'>Провайдер</th><th style='padding:14px 16px'>Статус</th><th style='padding:14px 16px'>Модели</th></tr></thead>
      <tbody>{''.join(rows) or "<tr><td style='padding:14px 16px' colspan='3'>Нет провайдеров</td></tr>"}</tbody>
    </table>
  </div>
  <p style='margin:18px 0 0;color:#cac4d0;font-size:13px'>/health · /api/status · /v1/models</p>
</div></body>""".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        try:
            self.wfile.write(page)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def health_page(self):
        up = int(time.time() - START_TIME)
        h, rem = divmod(up, 3600)
        m, sec = divmod(rem, 60)
        page = f"""<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>ccweb · health</title>
<body style='font-family:system-ui;margin:0;background:#141218;color:#e6e0e9;min-height:100vh;display:flex;align-items:center;justify-content:center'>
<div style='background:#211f26;border-radius:24px;padding:32px 40px;text-align:center;min-width:260px'>
  <div style='font-size:56px;color:#7bd88f;line-height:1'>●</div>
  <h1 style='margin:12px 0 4px;font-size:28px'>Всё работает</h1>
  <p style='margin:0 0 18px;color:#cac4d0'>ccweb отвечает на запросы</p>
  <div style='color:#cac4d0;font-size:14px'>Аптайм: <b style='color:#e6e0e9'>{h}ч {m}м {sec}с</b></div>
  <p style='margin:18px 0 0;font-size:13px'><a href='/status' style='color:#d0bcff'>подробный статус</a></p>
</div></body>""".encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        try:
            self.wfile.write(page)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path.startswith("/health"):
            if "text/html" in self.headers.get("Accept", ""):
                return self.health_page()
            return self.json({"ok": True})
        if self.path == "/status" or self.path.startswith("/status?"):
            return self.status_page()
        if not self.authorized():
            return self.deny()
        if self.path.startswith("/api/state"):
            active = find_source(ACTIVE_ID)
            now = time.time()
            return self.json(
                {
                    "model": (active or {}).get("models", [MODEL])[0] if active else MODEL,
                    "base": (active or {}).get("base") or API_BASE,
                    "provider": (active or {}).get("name") or "авто",
                    "keyless": bool((active or {}).get("keyless")),
                    "workdir": str(WORKDIR),
                    "mock": MOCK,
                    "limits": {
                        (find_source(pid) or {}).get("name", pid): human_eta(until - now)
                        for pid, until in LIMITS.items()
                        if until > now
                    },
                }
            )
        if self.path.startswith("/api/status"):
            return self.json(status_payload())
        if self.path.startswith("/api/providers"):
            sources = [
                {
                    "id": "ccweb",
                    "name": "ccweb (авто)",
                    "base": "",
                    "models": ["auto"],
                    "tail": "",
                    "keyless": True,
                    "active": ACTIVE_ID == "ccweb",
                }
            ]
            for s in all_sources():
                sources.append({
                    "id": s["id"],
                    "name": s["name"],
                    "base": s.get("base") or s["endpoint"],
                    "models": s["models"][:4],
                    "tail": (s.get("key") or "")[-4:],
                    "keyless": bool(s.get("keyless")),
                    "active": s["id"] == ACTIVE_ID,
                })
            return self.json({"sources": sources})
        if self.path.startswith("/api/skills"):
            return self.json({"skills": list_skills()})
        if self.path.startswith("/api/keys"):
            now = _now_ms()
            keys = [public_key(k, now) for k in load_api_keys()]
            keys.sort(key=lambda x: x.get("created_at") or 0, reverse=True)
            return self.json({"keys": keys})
        if self.path.startswith("/api/catalog"):
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            try:
                res = catalog_search(
                    (query.get("q") or [""])[0],
                    tools_only=(query.get("tools") or ["1"])[0] != "0",
                    free_only=(query.get("free") or ["0"])[0] == "1",
                    limit=min(int((query.get("limit") or ["40"])[0]), 100),
                )
            except Exception as e:
                return self.json({"error": str(e)[:200], "results": []}, 500)
            return self.json(res)
        if self.path.startswith("/api/session/"):
            sid = self.path.rsplit("/", 1)[-1].split("?")[0]
            return self.json({"messages": get_session(sid).messages})

        # Свой OpenAI-совместимый API (один ключ ccweb -> цепочка провайдеров)
        if self.path.startswith("/v1/models"):
            models = []
            seen = set()
            for s in all_sources():
                for m in s.get("models") or []:
                    mid = m if ("/" in m or s["id"] == "custom") else f"{s['id']}/{m}"
                    if mid in seen:
                        continue
                    seen.add(mid)
                    models.append({"id": mid, "object": "model", "owned_by": s.get("name")})
            for mid in ("auto", "ccweb"):
                models.insert(0, {"id": mid, "object": "model", "owned_by": "ccweb"})
            return self.json({"object": "list", "data": models})

        return self.static()

    def do_POST(self):
        if not self.authorized():
            self.deny()
            return
        length = int(self.headers.get("Content-Length") or 0)
        is_skill_install = self.path.startswith("/api/skills/install")
        if is_skill_install and length > MAX_SKILL_UPLOAD:
            return self.json({"error": "файл слишком большой (максимум 20 МБ)"}, 413)
        raw = self.rfile.read(length) if length else b""
        if is_skill_install:
            query = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            filename = (query.get("name") or [""])[0] or self.headers.get("X-Filename") or "skill.skill"
            try:
                info = install_skill(raw, filename)
            except Exception as e:
                return self.json({"error": str(e)[:300]}, 400)
            return self.json({"ok": True, "skill": info, "skills": list_skills()})
        try:
            body = json.loads(raw or b"{}") if raw else {}
        except Exception:
            body = {}

        # Свой OpenAI-совместимый API: можно подключить как обычный провайдер
        if self.path.startswith("/v1/chat/completions"):
            try:
                data = proxy_chat(body)
                return self.json(data)
            except Exception as e:
                return self.json({"error": {"message": str(e)[:500], "type": "ccweb_error"}}, 502)

        # Управление API-ключами (срок: 7 дней / 90 дней / бессрочно)
        if self.path == "/api/keys":
            name = (body.get("name") or "ключ").strip()[:60]
            days = body.get("days")
            if days in ("never", "none", "null", "", None):
                days = None
            else:
                try:
                    days = int(days)
                except Exception:
                    return self.json({"error": "days должен быть 7, 90 или never"}, 400)
                if days not in (7, 90):
                    return self.json({"error": "разрешён срок: 7, 90 или never"}, 400)
            item = issue_api_key(name, days)
            pub = public_key(item)
            pub["key"] = item["key"]  # показываем один раз
            return self.json({"ok": True, "item": pub})

        if self.path == "/api/keys/delete":
            kid = (body.get("id") or "").strip()
            keys = load_api_keys()
            new = [k for k in keys if k.get("id") != kid]
            if len(new) == len(keys):
                return self.json({"error": "ключ не найден"}, 404)
            save_api_keys(new)
            return self.json({"ok": True})

        if self.path == "/api/skills/delete":
            sid = (body.get("id") or "").strip()
            if not delete_skill(sid):
                return self.json({"error": "скилл не найден"}, 404)
            return self.json({"ok": True, "skills": list_skills()})

        if self.path == "/api/config":
            global API_BASE, API_KEY, MODEL, MOCK, ACTIVE_ID
            picked = find_source(body["use"]) if body.get("use") else None
            if picked:
                ACTIVE_ID = picked["id"]
                if picked.get("base"):
                    API_BASE = picked["base"]
                if picked.get("key"):
                    API_KEY = picked["key"]
                if picked.get("models"):
                    MODEL = picked["models"][0]
            # ручные поля (из настроек) — это "свой ключ/провайдер"
            manual = False
            if "base" in body:
                API_BASE = (body.get("base") or "").rstrip("/")
                manual = True
            if "model" in body:
                MODEL = body.get("model") or MODEL
                manual = True
            if "key" in body:
                k = (body.get("key") or "").strip()
                if k:
                    API_KEY = k
                manual = True
            if manual and not picked:
                # если указан свой ключ/адрес — используем его как активный провайдер
                if API_KEY and API_BASE:
                    saved = upsert_saved_provider(body.get("name") or "свой ключ", API_BASE, API_KEY, MODEL)
                    ACTIVE_ID = (saved or {}).get("id") or "custom"
                else:
                    ACTIVE_ID = ACTIVE_ID or "ccweb"
            MOCK = False
            CONFIG_FILE.write_text(
                json.dumps(
                    {"base": API_BASE, "key": API_KEY, "model": MODEL, "provider": ACTIVE_ID},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.chmod(CONFIG_FILE, 0o600)
            return self.json({"ok": True, "mock": MOCK, "provider": ACTIVE_ID})

        if self.path == "/api/abort":
            get_session(body.get("session", "")).stop = True
            return self.json({"ok": True})

        if self.path == "/api/reset":
            sid = body.get("session", "")
            s = get_session(sid)
            s.messages = []
            s.save()
            return self.json({"ok": True})

        if self.path == "/api/run":
            sid = body.get("session") or uuid.uuid4().hex[:10]
            text = body.get("text", "")
            session = get_session(sid)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True

            def emit(event):
                try:
                    self.wfile.write(f"data: {json.dumps(event, ensure_ascii=False)}\n\n".encode())
                    self.wfile.flush()
                except Exception:
                    pass

            emit({"type": "session", "id": sid})
            try:
                agent_loop(session, text, emit)
            except Exception:
                emit({"type": "error", "text": traceback.format_exc()[-800:]})
            return

        self.json({"error": "not found"}, 404)

    def json(self, obj, code=200):
        data = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def static(self):
        rel = self.path.split("?")[0].lstrip("/") or "index.html"
        path = (WEB / rel).resolve()
        if not str(path).startswith(str(WEB)) or not path.is_file():
            path = WEB / "index.html"
        ctype = {
            ".html": "text/html; charset=utf-8",
            ".css": "text/css; charset=utf-8",
            ".js": "text/javascript; charset=utf-8",
            ".webmanifest": "application/manifest+json; charset=utf-8",
            ".json": "application/json; charset=utf-8",
            ".svg": "image/svg+xml",
            ".png": "image/png",
            ".gif": "image/gif",
            ".webp": "image/webp",
            ".ico": "image/x-icon",
        }.get(path.suffix, "application/octet-stream")
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        # service worker должен управлять всем приложением
        if path.name == "sw.js":
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Service-Worker-Allowed", "/")
        # один раз открыли ?t=КЛЮЧ — запоминаем в куке, чтобы приложение
        # открывалось с домашнего экрана уже без параметра в адресе
        if TOKEN and f"t={TOKEN}" in (self.path or ""):
            self.send_header(
                "Set-Cookie", f"ccweb_token={TOKEN}; Path=/; Max-Age=31536000; SameSite=Lax"
            )
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            pass


def status_payload():
    now = time.time()
    providers = []
    for s in all_sources():
        until = LIMITS.get(s["id"], 0)
        providers.append({
            "id": s["id"],
            "name": s["name"],
            "keyless": bool(s.get("keyless")),
            "models": (s.get("models") or [])[:6],
            "status": "limited" if until > now else "ready",
            "retry_in_seconds": int(until - now) if until > now else 0,
            "retry_human": human_eta(until - now) if until > now else "",
        })
    keys = [public_key(k) for k in load_api_keys()]
    return {
        "ok": True,
        "name": "ccweb",
        "provider": (find_source(ACTIVE_ID) or custom_source() or {}).get("name") or "авто",
        "workdir": str(WORKDIR),
        "providers": providers,
        "keys": {
            "total": len(keys),
            "active": sum(1 for k in keys if k["status"] == "active"),
            "expired": sum(1 for k in keys if k["status"] == "expired"),
        },
    }


def cli(argv):
    """Мини-консоль: генератор ключей и статус."""
    if len(argv) < 2:
        return False
    cmd = argv[1]

    if cmd == "key":
        sub = argv[2] if len(argv) > 2 else "list"
        if sub == "create":
            name = "ключ"
            days = None
            i = 3
            while i < len(argv):
                a = argv[i]
                if a == "--name" and i + 1 < len(argv):
                    name = argv[i + 1]; i += 2; continue
                if a == "--days" and i + 1 < len(argv):
                    v = argv[i + 1]; days = None if v in ("never", "0", "none") else int(v); i += 2; continue
                if a in ("--never",):
                    days = None; i += 1; continue
                # позиционный: имя или срок
                if a.isdigit():
                    days = int(a)
                elif a == "never":
                    days = None
                else:
                    name = a
                i += 1
            item = issue_api_key(name, days)
            print("Ключ создан (сохрани, показывается один раз):")
            print(item["key"])
            exp = "бессрочно" if not item.get("expires_at") else time.strftime("%Y-%m-%d %H:%M", time.localtime(item["expires_at"]/1000))
            print(f"имя: {item['name']}  срок: {exp}  id: {item['id']}")
            return True

        if sub == "list":
            keys = [public_key(k) for k in load_api_keys()]
            if not keys:
                print("Ключей нет.")
                return True
            for k in keys:
                exp = "бессрочно" if not k.get("expires_at") else time.strftime("%Y-%m-%d", time.localtime(k["expires_at"]/1000))
                print(f"{k['id']}  {k['status']:7}  {exp:10}  {k['preview']}  {k['name']}")
            return True

        if sub in ("revoke", "delete", "rm"):
            kid = argv[3] if len(argv) > 3 else ""
            if not kid:
                print("Укажи id: python3 server.py key revoke <id>")
                return True
            keys = load_api_keys()
            new = [k for k in keys if k.get("id") != kid]
            if len(new) == len(keys):
                print("Ключ не найден:", kid)
            else:
                save_api_keys(new)
                print("Удалён:", kid)
            return True

        print("Команды: key create [name] [--days 7|90|never] | key list | key revoke <id>")
        return True

    if cmd == "status":
        s = status_payload()
        print(f"ccweb статус: {s['provider']}  папка: {s['workdir']}")
        print("Провайдеры:")
        for p in s["providers"]:
            mark = "OK" if p["status"] == "ready" else "ЛИМИТ"
            extra = f" (ещё {p['retry_human']})" if p["retry_human"] else ""
            print(f"  [{mark}] {p['name']}{extra}")
        k = s["keys"]
        print(f"Ключи API: всего {k['total']}, активных {k['active']}, истёкших {k['expired']}")
        return True

    return False


def main():
    global ACTIVE_ID
    if not ACTIVE_ID:
        ACTIVE_ID = "ccweb"
    active = find_source(ACTIVE_ID) or custom_source()
    print(f"ccweb  провайдер={(active or {}).get('name') or 'ccweb (авто)'}  папка={WORKDIR}")
    print(f"открой http://{HOST}:{PORT}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()


if __name__ == "__main__":
    try:
        if cli(sys.argv):
            raise SystemExit(0)
        main()
    except KeyboardInterrupt:
        pass
