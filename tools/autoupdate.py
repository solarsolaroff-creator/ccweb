#!/usr/bin/env python3
"""Безопасное фоновое автообновление репозитория ccweb.

Запускается из GitHub Actions (.github/workflows/autoupdate.yml):
- анализирует последний дифф / состояние репозитория;
- просит локальный ccweb-агент внести небольшие полезные правки (код/доки/тесты);
- проверяет изменения на секреты, массовые удаления и правку workflows;
- запускает проверки и smoke-тест сервера;
- коммитит и пушит только в целевую ветку (по умолчанию `autoupdate`,
  main/master запрещены);
- при ошибке/конфликте/провале тестов откатывает изменения и пишет отчёт
  в job summary, artifact и (при возможности) GitHub issue.

Скрипт никогда не печатает и не коммитит секреты.
"""

import json
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPORT_FILE = Path(os.environ.get("RUNNER_TEMP") or tempfile.gettempdir()) / "autoupdate-report.md"
REPORT_LINES = []
REDACT = []


class Failure(RuntimeError):
    pass


def redact(text):
    s = str(text or "")
    for secret in REDACT:
        if secret and len(secret) >= 6:
            s = s.replace(secret, "***")
    return s


def log(msg):
    line = redact(msg)
    print(line, flush=True)
    REPORT_LINES.append(line)


def git(*args, check=True, timeout=180):
    res = subprocess.run(
        ["git", *args],
        cwd=ROOT,
        text=True,
        capture_output=True,
        timeout=timeout,
    )
    if check and res.returncode != 0:
        out = redact((res.stdout or "") + "\n" + (res.stderr or ""))
        raise Failure(f"git {' '.join(args)} → код {res.returncode}: {out[-1200:]}")
    return res


def write_report(status, title, details=""):
    body = [f"# {title}", "", f"**Статус:** {status}", ""]
    if details:
        body.append(details.strip())
        body.append("")
    if REPORT_LINES:
        body.append("## Лог")
        body.append("")
        body.extend(f"- {line}" for line in REPORT_LINES[-80:])
    md = redact("\n".join(body).rstrip()) + "\n"
    try:
        REPORT_FILE.parent.mkdir(parents=True, exist_ok=True)
        REPORT_FILE.write_text(md, encoding="utf-8")
    except Exception as e:
        print(f"не удалось записать отчёт: {e}", file=sys.stderr)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        try:
            with open(summary, "a", encoding="utf-8") as f:
                f.write(md + "\n")
        except Exception:
            pass
    return md


def publish_failure_issue(title, body):
    token = os.environ.get("_AUTOUPDATE_GH_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not token or not repo or os.environ.get("AUTOUPDATE_DRY_RUN") == "1":
        return
    api = f"https://api.github.com/repos/{repo}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "ccweb-autoupdate",
    }
    run_url = ""
    if os.environ.get("GITHUB_SERVER_URL") and os.environ.get("GITHUB_RUN_ID"):
        run_url = f"{os.environ['GITHUB_SERVER_URL']}/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    text = redact(body)
    if run_url:
        text += f"\n\nЗапуск: {run_url}"
    text = text[:12000]

    try:
        # ищем открытый issue автообновления, чтобы не плодить дубли
        existing = None
        req = urllib.request.Request(api + "/issues?state=open&per_page=50", headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            issues = json.loads(r.read().decode())
        for it in issues:
            if it.get("pull_request"):
                continue
            if str(it.get("title", "")).startswith("[autoupdate]"):
                existing = it
                break
        if existing:
            req = urllib.request.Request(
                f"{api}/issues/{existing['number']}/comments",
                data=json.dumps({"body": text}).encode(),
                headers=headers,
            )
            urllib.request.urlopen(req, timeout=20).read()
            log(f"отчёт добавлен комментарием в issue #{existing['number']}")
        else:
            req = urllib.request.Request(
                api + "/issues",
                data=json.dumps({"title": "[autoupdate] " + title[:120], "body": text}).encode(),
                headers=headers,
            )
            urllib.request.urlopen(req, timeout=20).read()
            log("создан issue с отчётом об ошибке автообновления")
    except Exception as e:
        log(f"не удалось записать отчёт в issue: {type(e).__name__}: {str(e)[:200]}")


def resolve_failure_issue(success_text):
    """Закрывает открытый issue об ошибке после успешного запуска."""
    token = os.environ.get("_AUTOUPDATE_GH_TOKEN") or ""
    repo = os.environ.get("GITHUB_REPOSITORY") or ""
    if not token or not repo or os.environ.get("AUTOUPDATE_DRY_RUN") == "1":
        return
    api = f"https://api.github.com/repos/{repo}"
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "ccweb-autoupdate",
    }
    try:
        req = urllib.request.Request(api + "/issues?state=open&per_page=50", headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            issues = json.loads(r.read().decode())
        for it in issues:
            if it.get("pull_request"):
                continue
            if str(it.get("title", "")).startswith("[autoupdate]"):
                body = redact(success_text)[:4000]
                req = urllib.request.Request(
                    f"{api}/issues/{it['number']}/comments",
                    data=json.dumps({"body": body}).encode(),
                    headers=headers,
                )
                urllib.request.urlopen(req, timeout=20).read()
                req = urllib.request.Request(
                    f"{api}/issues/{it['number']}",
                    data=json.dumps({"state": "closed"}).encode(),
                    headers=headers,
                    method="PATCH",
                )
                urllib.request.urlopen(req, timeout=20).read()
                log(f"issue #{it['number']} автообновления закрыт как решённый")
    except Exception as e:
        log(f"не удалось закрыть issue автообновления: {type(e).__name__}: {str(e)[:200]}")


# ─────────────────────────── пути и секреты ───────────────────────────

def is_secret_path(path):
    p = str(path or "").replace("\\", "/").lower()
    base = p.rsplit("/", 1)[-1]
    if base == ".env" or base.startswith(".env."):
        return True
    if base in (".npmrc", ".pypirc", ".netrc", "credentials", "credentials.json", "id_rsa", "id_ed25519"):
        return True
    if base.startswith("id_rsa") or base.startswith("id_ed25519"):
        return True
    if any(base.endswith(s) for s in (".pem", ".key", ".p12", ".pfx", ".jks", ".keystore")):
        return True
    if "/secrets/" in p or "/.secrets/" in p or base.startswith("secret.") or base.startswith("secrets."):
        return True
    if "token" in base and any(base.endswith(ext) for ext in (".json", ".txt", ".env", ".yml", ".yaml")):
        return True
    return False


def is_protected_path(path):
    p = str(path or "").replace("\\", "/")
    if p.startswith(".github/workflows/"):
        return True
    if p == ".git" or p.startswith(".git/"):
        return True
    return is_secret_path(p)


SECRET_VALUE_RE = re.compile(
    r"(?:"
    r"sk-[A-Za-z0-9_-]{20,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|-----BEGIN (?:RSA |EC |DSA |OPENSSH )?PRIVATE KEY-----"
    r"|ccw_[a-f0-9]{24,}"
    r")"
)


def validate_branch_name(branch):
    if not branch or branch in ("main", "master", "HEAD"):
        raise Failure("целевая ветка main/master запрещена: укажи другую ветку (например autoupdate)")
    if not re.fullmatch(r"[A-Za-z0-9._/-]{1,100}", branch) or ".." in branch or branch.startswith("/") or branch.endswith("/"):
        raise Failure(f"некорректное имя целевой ветки: {branch}")


# ─────────────────────────── контекст / дифф ───────────────────────────

def collect_diff_context():
    base = (os.environ.get("AUTOUPDATE_BASE") or "").strip()
    sha = (os.environ.get("AUTOUPDATE_SHA") or "").strip() or "HEAD"
    rng = None
    if base and set(base) != {"0"}:
        if git("cat-file", "-e", f"{base}^{{commit}}", check=False).returncode == 0:
            rng = f"{base}..{sha}"
    if not rng:
        if git("rev-parse", "--verify", "HEAD~1", check=False).returncode == 0:
            rng = "HEAD~1..HEAD"
    log_lines = git("log", "-8", "--oneline", "--decorate", check=False).stdout.strip()
    if not rng:
        return log_lines, "(история из одного коммита — диффа нет)"

    names_res = git("diff", "--name-only", "--no-renames", rng, check=False)
    names = [n for n in names_res.stdout.splitlines() if n.strip()]
    safe_names = [n for n in names if not is_secret_path(n)]
    skipped = [n for n in names if is_secret_path(n)]
    if skipped:
        log(f"в дифф для агента не включены чувствительные пути: {', '.join(skipped[:5])}")
    if not safe_names:
        return log_lines, "(изменений в безопасных файлах нет)"
    diff_res = git("diff", "--no-color", "--unified=1", rng, "--", *safe_names, check=False)
    diff = diff_res.stdout or ""
    if len(diff) > 30000:
        diff = diff[:30000] + "\n... (дифф обрезан, полный смотри через git diff)"
    return log_lines, diff


def build_prompt(trigger, log_lines, diff, agent_instruction):
    extra = (agent_instruction or "").strip()
    extra_block = f"\nДополнительная инструкция пользователя:\n{extra}\n" if extra else ""
    return f"""Ты — автономный агент автообновления репозитория ccweb.
Работай только в текущей папке проекта ({ROOT}). Не выходи за её пределы.

Триггер запуска: {trigger}.
Последние коммиты:
{log_lines or '(нет)'}

Дифф последних изменений:
```diff
{diff}
```
{extra_block}
Задача:
1. Проанализируй дифф и состояние репозитория (при необходимости посмотри файлы через read/grep/glob/bash).
2. Внеси небольшие осмысленные правки в код, документацию или проверки, если они нужны:
   - исправь явные баги/описки/рассинхрон документации с кодом;
   - добавь недостающие проверки/тесты, если это уместно и не требует тяжёлых зависимостей;
   - не делай масштабный рефакторинг, переименования и смену стиля без причины.
3. Если всё уже в порядке и полезных правок нет — ничего не меняй и ответь «изменения не нужны».
4. Обязательно проверь синтаксис изменённых файлов (python3 -m py_compile, node --check, json.tool и т.п.).
5. В конце ответь кратко (1–2 предложения), что именно изменено — это станет сообщением коммита.

Строгие ограничения безопасности:
- НЕ запускай git commit, git push, git reset, git clean, git checkout/switch, git merge/rebase, git tag, git remote. Коммит и пуш сделает внешний скрипт.
- НЕ трогай секреты и чувствительные файлы: .env*, *.pem, *.key, id_rsa*, файлы токенов/ключей, .git/config.
- НЕ изменяй .github/workflows/ (автоматизация не должна менять сама себя).
- НЕ удаляй файлы массово; максимум 1–2 осмысленных удаления, лучше не удалять вовсе.
- Не устанавливай тяжёлые пакеты и не лазь в сеть без крайней необходимости.
- Не печатай переменные окружения и секреты.
"""


# ─────────────────────────── окружение агента ───────────────────────────

def model_env():
    """Параметры модели для локального сервера ccweb.

    Приоритет: секреты репозитория (CCWEB_API_BASE/CCWEB_API_KEY/CCWEB_MODEL).
    Если ключа и адреса нет — локальная модель раннера (Ollama), чтобы
    автообновление работало без внешних ключей и бесплатных API.
    """
    env = {}
    for k in ("CCWEB_API_BASE", "CCWEB_API_KEY", "CCWEB_MODEL", "CCWEB_PROVIDER", "CCWEB_MOCK"):
        v = (os.environ.get(k) or "").strip()
        if v:
            env[k] = v
    if not env.get("CCWEB_API_KEY") and not env.get("CCWEB_API_BASE"):
        env["CCWEB_API_BASE"] = (os.environ.get("AUTOUPDATE_LOCAL_API_BASE") or "http://127.0.0.1:11434/v1").rstrip("/")
        env["CCWEB_API_KEY"] = "ollama-local"
        env["CCWEB_MODEL"] = (os.environ.get("AUTOUPDATE_LOCAL_MODEL") or "qwen2.5-coder:7b").strip()
    return env


def agent_env():
    allowed = [
        "PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "PYTHONIOENCODING",
        "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy",
        "SSL_CERT_FILE", "REQUESTS_CA_BUNDLE",
    ]
    env = {k: os.environ[k] for k in allowed if os.environ.get(k)}
    env.update(model_env())
    env["PYTHONUNBUFFERED"] = "1"
    return env


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_server(store_dir):
    port = free_port()
    token = secrets.token_hex(24)
    env = agent_env()
    env.update({
        "CCWEB_HOST": "127.0.0.1",
        "PORT": str(port),
        "CCWEB_WORKDIR": str(ROOT),
        "CCWEB_STORE": str(store_dir),
        "CCWEB_TOKEN": token,
        "CCWEB_MAX_STEPS": os.environ.get("CCWEB_MAX_STEPS", "12"),
        "CCWEB_SANDBOX": "0",
    })
    log_path = Path(store_dir) / "server.log"
    logf = open(log_path, "w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, str(ROOT / "server.py")],
        cwd=ROOT,
        env=env,
        stdout=logf,
        stderr=subprocess.STDOUT,
        text=True,
    )
    base_url = f"http://127.0.0.1:{port}"
    deadline = time.time() + 25
    ok = False
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        try:
            with urllib.request.urlopen(base_url + "/health", timeout=1) as r:
                if r.status == 200:
                    ok = True
                    break
        except Exception:
            time.sleep(0.25)
    if not ok:
        stop_server(proc, logf)
        tail = ""
        try:
            tail = log_path.read_text(encoding="utf-8", errors="replace")[-2000:]
        except Exception:
            pass
        raise Failure("ccweb-сервер не запустился: " + redact(tail))
    return proc, base_url, token, logf, log_path


def stop_server(proc, logf):
    try:
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)
    except Exception:
        pass
    try:
        if logf:
            logf.close()
    except Exception:
        pass


def request_agent(base_url, token, prompt):
    payload = json.dumps({"session": "autoupdate-" + uuid.uuid4().hex[:8], "text": prompt}, ensure_ascii=False).encode()
    req = urllib.request.Request(
        base_url + "/api/run",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {token}",
        },
    )
    texts = []
    errors = []
    tools = 0
    done = False
    with urllib.request.urlopen(req, timeout=900) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").strip()
            if not line.startswith("data:"):
                continue
            try:
                ev = json.loads(line[5:].strip())
            except Exception:
                continue
            typ = ev.get("type")
            if typ == "text":
                texts.append(ev.get("text") or "")
            elif typ == "tool":
                tools += 1
                log(f"агент: инструмент {ev.get('name')}")
            elif typ == "error":
                errors.append(ev.get("text") or "ошибка агента")
            elif typ == "done":
                done = True
    if errors:
        raise Failure("агент ccweb сообщил об ошибке: " + redact(errors[-1])[:1500])
    if not done:
        raise Failure("поток агента оборвался без завершения")
    return "\n".join(texts).strip(), tools


# ─────────────────────────── проверки изменений ───────────────────────────

def changed_files():
    tracked = git("diff", "--name-only", "--no-renames", "HEAD", check=False).stdout.splitlines()
    untracked = git("ls-files", "--others", "--exclude-standard", check=False).stdout.splitlines()
    files = sorted({p.strip() for p in tracked + untracked if p.strip()})
    names = git("diff", "--name-status", "--no-renames", "HEAD", check=False).stdout.splitlines()
    status = {}
    for line in names:
        parts = line.split("\t", 1)
        if len(parts) == 2:
            status[parts[1].strip()] = parts[0].strip()[:1]
    return files, status


def validate_changes(files, status):
    if not files:
        return
    bad = [f for f in files if is_protected_path(f)]
    if bad:
        raise Failure("запрещённые для автообновления пути: " + ", ".join(bad[:8]))
    deleted = [f for f, st in status.items() if st == "D"]
    if len(deleted) > 2:
        raise Failure("массовое удаление файлов запрещено: " + ", ".join(deleted[:8]))
    if len(files) > 25:
        raise Failure(f"слишком много изменённых файлов за один запуск: {len(files)}")
    symlinks = []
    for f in files:
        p = ROOT / f
        if p.is_symlink():
            symlinks.append(f)
    if symlinks:
        raise Failure("создание/изменение симлинков запрещено: " + ", ".join(symlinks[:8]))

    diff = git("diff", "--no-color", "--unified=0", "HEAD", check=False).stdout or ""
    # добавим содержимое новых файлов для проверки на секреты
    for f in files:
        if status.get(f) == "?" or f not in status:
            p = ROOT / f
            try:
                if p.is_file() and p.stat().st_size <= 200_000:
                    txt = p.read_text(encoding="utf-8", errors="ignore")
                    added = "\n".join("+" + ln for ln in txt.splitlines())
                    diff += "\n" + added
            except Exception:
                pass
    for line in diff.splitlines():
        if line.startswith("+++") or line.startswith("---"):
            continue
        if line.startswith("+"):
            if SECRET_VALUE_RE.search(line):
                raise Failure("в изменениях найден похожий на секрет/токен фрагмент — правки отклонены")
    log(f"изменено файлов: {len(files)}" + (f", удалено: {len(deleted)}" if deleted else ""))


def run_checks(files):
    py_files = [ROOT / f for f in files if f.endswith(".py") and (ROOT / f).is_file()]
    if py_files:
        res = subprocess.run([sys.executable, "-m", "py_compile", *[str(p) for p in py_files]], cwd=ROOT, text=True, capture_output=True)
        if res.returncode != 0:
            raise Failure("py_compile упал: " + redact((res.stdout + res.stderr)[-1200:]))
        log(f"py_compile ок ({len(py_files)})")

    js_files = [f for f in files if f.endswith(".js") and (ROOT / f).is_file()]
    if js_files:
        node = shutil.which("node")
        if node:
            for f in js_files:
                res = subprocess.run([node, "--check", str(ROOT / f)], cwd=ROOT, text=True, capture_output=True)
                if res.returncode != 0:
                    raise Failure(f"node --check упал для {f}: " + redact((res.stdout + res.stderr)[-1000:]))
            log(f"node --check ок ({len(js_files)})")
        else:
            log("node не найден — проверка JS пропущена")

    json_files = [f for f in files if f.endswith(".json") and (ROOT / f).is_file()]
    for f in json_files:
        try:
            json.loads((ROOT / f).read_text(encoding="utf-8"))
        except Exception as e:
            raise Failure(f"невалидный JSON {f}: {e}")
    if json_files:
        log(f"JSON ок ({len(json_files)})")

    bash_files = [f for f in files if f.endswith(".sh") and (ROOT / f).is_file()]
    for f in bash_files:
        res = subprocess.run(["bash", "-n", str(ROOT / f)], cwd=ROOT, text=True, capture_output=True)
        if res.returncode != 0:
            raise Failure(f"bash -n упал для {f}: " + redact((res.stdout + res.stderr)[-800:]))
    if bash_files:
        log(f"bash -n ок ({len(bash_files)})")

    # smoke-тест: сервер должен запускаться и отвечать на /health и /api/state
    store = tempfile.mkdtemp(prefix="ccweb-autoupdate-smoke-")
    proc = logf = None
    try:
        proc, base_url, token, logf, _log_path = start_server(store)
        req = urllib.request.Request(base_url + "/api/state", headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=10) as r:
            if r.status != 200:
                raise Failure(f"smoke-тест /api/state вернул HTTP {r.status}")
        log("smoke-тест сервера ок")
    finally:
        stop_server(proc, logf)
        shutil.rmtree(store, ignore_errors=True)


# ─────────────────────────── основная логика ───────────────────────────

def prepare_branch(branch):
    dirty = git("status", "--porcelain").stdout.strip()
    if dirty:
        raise Failure("рабочее дерево не чистое — автообновление не трогает чужие незакоммиченные файлы")
    remote_ref = f"refs/remotes/origin/{branch}"
    exists = git("show-ref", "--verify", "--quiet", remote_ref, check=False).returncode == 0
    if exists:
        git("checkout", "-B", branch, f"origin/{branch}")
        main_ref = "origin/main" if git("show-ref", "--verify", "--quiet", "refs/remotes/origin/main", check=False).returncode == 0 else None
        if main_ref:
            res = git("merge", "--no-edit", main_ref, check=False)
            if res.returncode != 0:
                git("merge", "--abort", check=False)
                raise Failure(f"конфликт слияния {branch} с {main_ref} — изменения не отправлены")
        log(f"ветка {branch} подготовлена (слита с {main_ref or 'текущей веткой'})")
    else:
        git("checkout", "-B", branch)
        log(f"создана локальная ветка {branch}")
    return git("rev-parse", "HEAD").stdout.strip()


def rollback(rollback_sha):
    try:
        git("reset", "--hard", rollback_sha, check=False)
        git("clean", "-fd", check=False)
        log("изменения откачены")
    except Exception as e:
        log(f"ошибка отката: {e}")


def commit_message(summary, files):
    text = re.sub(r"\s+", " ", str(summary or "")).strip()
    text = re.sub(r"^[#>*\-\s]+", "", text)
    if not text or text.lower().startswith("изменения не нужны"):
        text = f"автообновление ({len(files)} файл.)"
    line = text.splitlines()[0][:100].strip()
    if not line:
        line = f"автообновление ({len(files)} файл.)"
    prefix = "chore(autoupdate): "
    if line.lower().startswith(prefix):
        return line
    return prefix + line


def main():
    # забираем токен из окружения и убираем его из env до запуска агента
    gh_token = os.environ.pop("GITHUB_TOKEN", "")
    if gh_token:
        os.environ["_AUTOUPDATE_GH_TOKEN"] = gh_token
        REDACT.append(gh_token)
    for key_name in ("CCWEB_API_KEY", "OPENROUTER_API_KEY"):
        val = os.environ.get(key_name)
        if val:
            REDACT.append(val)

    branch = (os.environ.get("AUTOUPDATE_BRANCH") or "autoupdate").strip()
    trigger = os.environ.get("GITHUB_EVENT_NAME") or "manual"
    instruction = os.environ.get("AUTOUPDATE_INSTRUCTION") or ""

    proc = logf = None
    store = None
    rollback_sha = None
    switched = False
    try:
        validate_branch_name(branch)
        # git identity (workflow обычно уже задаёт)
        if not git("config", "user.email", check=False).stdout.strip():
            git("config", "user.email", "ccweb-autoupdate@users.noreply.github.com")
        if not git("config", "user.name", check=False).stdout.strip():
            git("config", "user.name", "ccweb-autoupdate")

        dirty = git("status", "--porcelain").stdout.strip()
        if dirty:
            raise Failure("рабочее дерево не чистое — автообновление не трогает чужие незакоммиченные файлы")

        log_lines, diff = collect_diff_context()
        log(f"триггер: {trigger}, целевая ветка: {branch}")

        rollback_sha = prepare_branch(branch)
        switched = True

        prompt = build_prompt(trigger, log_lines, diff, instruction)
        store = tempfile.mkdtemp(prefix="ccweb-autoupdate-store-")
        me = model_env()
        src = me.get("CCWEB_API_BASE") or "ccweb"
        log(f"модель: {me.get('CCWEB_MODEL') or 'auto'} @ {src}")
        if me.get("CCWEB_API_BASE") == "http://127.0.0.1:11434/v1":
            log("внешний ключ модели не задан — используется локальная модель раннера")
        proc, base_url, agent_token, logf, log_path = start_server(store)
        REDACT.append(agent_token)
        log("ccweb-агент запущен, передаю задачу...")
        summary, tools = request_agent(base_url, agent_token, prompt)
        stop_server(proc, logf)
        proc = logf = None
        log(f"агент завершил работу (инструментов: {tools})")

        files, status = changed_files()
        if not files:
            log("полезных изменений нет — коммит и пуш не требуются")
            write_report("ok", "ccweb autoupdate: изменений не требуется", redact(summary)[:1500])
            resolve_failure_issue("Запуск автообновления прошёл успешно: полезных изменений не потребовалось, ошибка устранена.")
            return 0

        validate_changes(files, status)
        run_checks(files)

        msg = commit_message(summary, files)
        git("add", "-A")
        # на всякий случай проверяем, что в индекс не попали защищённые пути
        staged = git("diff", "--cached", "--name-only", "--no-renames").stdout.splitlines()
        bad = [f for f in staged if is_protected_path(f)]
        if bad:
            raise Failure("в индекс попали защищённые пути: " + ", ".join(bad[:8]))
        git("commit", "-m", msg)
        commit_sha = git("rev-parse", "HEAD").stdout.strip()

        if os.environ.get("AUTOUPDATE_DRY_RUN") == "1":
            log(f"DRY RUN: коммит {commit_sha[:8]} создан локально, пуш пропущен")
            write_report("ok", "ccweb autoupdate: dry run", f"Коммит: `{commit_sha[:8]}`\n\n{msg}")
            return 0

        repo = os.environ.get("GITHUB_REPOSITORY") or "solarsolaroff-creator/ccweb"
        if not gh_token:
            raise Failure("нет GITHUB_TOKEN для пуша")
        push_url = f"https://x-access-token:{gh_token}@github.com/{repo}.git"
        res = subprocess.run(
            ["git", "push", push_url, f"HEAD:refs/heads/{branch}"],
            cwd=ROOT,
            text=True,
            capture_output=True,
            timeout=180,
        )
        if res.returncode != 0:
            err = redact((res.stdout or "") + "\n" + (res.stderr or ""))[-1000:]
            raise Failure("git push отклонён: " + err)
        log(f"запушено в ветку {branch}: {commit_sha[:8]}")
        write_report(
            "ok",
            "ccweb autoupdate: обновление опубликовано",
            f"Ветка: `{branch}`\nКоммит: `{commit_sha[:8]}`\nСообщение: {msg}\nИзменено файлов: {len(files)}",
        )
        resolve_failure_issue(
            f"Запуск автообновления прошёл успешно: ветка `{branch}`, коммит `{commit_sha[:8]}` ({msg})."
        )
        return 0

    except Failure as e:
        msg = redact(str(e))
        log("ОШИБКА: " + msg)
        if switched and rollback_sha:
            rollback(rollback_sha)
        md = write_report("failure", "ccweb autoupdate: ошибка", msg)
        publish_failure_issue("ошибка автообновления", md)
        return 1
    except Exception as e:
        msg = f"{type(e).__name__}: {redact(str(e))}"
        log("НЕОЖИДАННАЯ ОШИБКА: " + msg)
        if switched and rollback_sha:
            rollback(rollback_sha)
        md = write_report("failure", "ccweb autoupdate: непредвиденная ошибка", msg)
        publish_failure_issue("непредвиденная ошибка автообновления", md)
        return 1
    finally:
        stop_server(proc, logf)
        if store:
            shutil.rmtree(store, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
