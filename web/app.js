// ccweb — клиент. Никаких зависимостей.

const $ = (id) => document.getElementById(id);
const chat = $("chat");
const empty = $("empty");
const input = $("input");
const btnSend = $("btn-send");
const btnStop = $("btn-stop");
const pet = $("pet");
const petLabel = $("pet-label");

let sessionId = localStorage.getItem("ccweb.session") || "";
let running = false;
let agentEl = null; // текущий блок ответа агента

// ─────────── питомец ───────────

function petEnabled() {
  return localStorage.getItem("ccweb.pet") !== "off";
}

function applyPetSetting() {
  const on = petEnabled();
  pet.style.display = on ? "" : "none";
  const cb = $("f-pet");
  if (cb) cb.checked = on;
  if (!on) {
    petLabel.textContent = "";
    petLabel.classList.remove("show");
  }
}

function setPet(state, label = "", tool = "") {
  if (!petEnabled()) return;
  petLabel.textContent = label;
  petLabel.classList.toggle("show", !!label);
  if (state === "think") Pet.play("thinking");
  else if (state === "work") Pet.play(Pet.forTool(tool));
  else if (state === "happy") Pet.flash(Pet.pick(["done", "celebrate", "hello"]));
  else if (state === "sad") Pet.flash("tool-failure");
  else Pet.idle();
}

pet.onclick = () => { if (petEnabled()) Pet.flash("celebrate"); };


// ─────────── mini markdown ───────────

const esc = (s) => s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
const escapeHtml = (s) =>
  String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

function md(src) {
  const blocks = [];
  let text = src.replace(/```(\w*)\n?([\s\S]*?)```/g, (_, lang, code) => {
    blocks.push(`<pre><code>${esc(code.replace(/\n$/, ""))}</code></pre>`);
    return `\u0000${blocks.length - 1}\u0000`;
  });

  text = esc(text);
  text = text.replace(/`([^`\n]+)`/g, "<code>$1</code>");
  text = text.replace(/^### (.+)$/gm, "<h3>$1</h3>");
  text = text.replace(/^## (.+)$/gm, "<h2>$1</h2>");
  text = text.replace(/^# (.+)$/gm, "<h1>$1</h1>");
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/\[([^\]]+)\]\((https?:[^)]+)\)/g, '<a href="$2" target="_blank">$1</a>');

  // списки
  text = text.replace(/(?:^|\n)((?:[-*] .+\n?)+)/g, (m, block) => {
    const items = block.trim().split("\n").map((l) => `<li>${l.replace(/^[-*] /, "")}</li>`).join("");
    return `\n<ul>${items}</ul>`;
  });

  // абзацы
  text = text
    .split(/\n{2,}/)
    .map((p) => (/^\s*<(ul|ol|h\d|pre)/.test(p) ? p : `<p>${p.replace(/\n/g, "<br>")}</p>`))
    .join("");

  return text.replace(/\u0000(\d+)\u0000/g, (_, i) => blocks[+i]);
}

// ─────────── отрисовка ───────────

function scroll() {
  chat.scrollTop = chat.scrollHeight;
}

function addUser(text) {
  empty?.classList.add("hidden");
  const el = document.createElement("div");
  el.className = "msg user";
  el.innerHTML = `<div class="body"></div>`;
  el.querySelector(".body").textContent = text;
  chat.appendChild(el);
  scroll();
}

function ensureAgent() {
  if (agentEl) return agentEl;
  agentEl = document.createElement("div");
  agentEl.className = "msg agent";
  agentEl.innerHTML = `<div class="body"></div>`;
  chat.appendChild(agentEl);
  return agentEl;
}

function addText(text) {
  const el = ensureAgent();
  const body = el.querySelector(".body");
  const div = document.createElement("div");
  div.innerHTML = md(text);
  body.appendChild(div);
  scroll();
}

function addStatus(text) {
  removeStatus();
  const el = document.createElement("div");
  el.className = "status";
  el.id = "status";
  el.innerHTML = `<span class="pulse"></span><span></span>`;
  el.querySelector("span:last-child").textContent = text;
  chat.appendChild(el);
  scroll();
}

function removeStatus() {
  $("status")?.remove();
}

function addTool(name, args) {
  const el = document.createElement("div");
  el.className = "tool";
  const arg = summarize(args);
  el.innerHTML = `
    <div class="tool-head">
      <span class="dot"></span>
      <span class="tool-name">${esc(name)}</span>
      <span class="tool-arg">${esc(arg)}</span>
    </div>
    <pre class="tool-body"></pre>`;
  el.querySelector(".tool-head").onclick = () => el.classList.toggle("open");
  chat.appendChild(el);
  scroll();
  return el;
}

function summarize(args) {
  if (!args) return "";
  const v = args.command || args.path || args.pattern || args.command;
  return v ? String(v).slice(0, 160) : "";
}

function addError(text) {
  const el = document.createElement("div");
  el.className = "err";
  el.textContent = text;
  chat.appendChild(el);
  scroll();
}

// ─────────── сеть ───────────

function setRunning(on) {
  running = on;
  btnSend.classList.toggle("hidden", on);
  btnStop.classList.toggle("hidden", !on);
  btnSend.disabled = on;
}

async function send() {
  const text = input.value.trim();
  if (!text || running) return;
  input.value = "";
  input.style.height = "auto";
  addUser(text);
  setRunning(true);
  agentEl = null;
  setPet("think", "думаю");

  let currentTool = null;

  try {
    const res = await fetch("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: sessionId, text }),
    });

    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let idx;
      while ((idx = buffer.indexOf("\n\n")) !== -1) {
        const chunk = buffer.slice(0, idx).trim();
        buffer = buffer.slice(idx + 2);
        if (!chunk.startsWith("data:")) continue;
        let ev;
        try {
          ev = JSON.parse(chunk.slice(5).trim());
        } catch {
          continue;
        }
        handle(ev);
      }
    }
  } catch (e) {
    addError("соединение оборвалось: " + e.message);
    setPet("sad", "обрыв");
  } finally {
    removeStatus();
    setRunning(false);
    currentTool = null;
  }

  function handle(ev) {
    switch (ev.type) {
      case "session":
        if (ev.id) {
          sessionId = ev.id;
          localStorage.setItem("ccweb.session", sessionId);
        }
        break;
      case "text":
        addText(ev.text);
        setPet("happy");
        break;
      case "status":
        addStatus(ev.text);
        setPet("think", ev.text);
        break;
      case "tool":
        removeStatus();
        agentEl = null;
        currentTool = addTool(ev.name, ev.args);
        setPet("work", summarize(ev.args) || ev.name, ev.name);
        break;
      case "tool_result": {
        let bad = false;
        if (currentTool) {
          const body = currentTool.querySelector(".tool-body");
          body.textContent = ev.text;
          bad = /^(ошибка|exit [1-9]|нет такого|фрагмент не найден|не удалось)/.test(ev.text);
          currentTool.querySelector(".dot").classList.add(bad ? "fail" : "done");
          currentTool = null;
        }
        setPet(bad ? "sad" : "think", "");
        break;
      }
      case "log":
        break;
      case "error":
        removeStatus();
        addError(ev.text);
        setPet("sad", "ошибка");
        break;
      case "done":
        removeStatus();
        setPet("happy");
        break;
    }
  }
}

async function stop() {
  await fetch("/api/abort", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session: sessionId }),
  });
}

async function newChat() {
  if (sessionId) {
    await fetch("/api/reset", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session: sessionId }),
    });
  }
  sessionId = "";
  localStorage.removeItem("ccweb.session");
  chat.innerHTML = "";
  chat.appendChild(empty);
  empty.classList.remove("hidden");
  agentEl = null;
}

// ─────────── настройки ───────────

async function openSettings() {
  const s = await (await fetch("/api/state")).json();
  $("f-base").value = s.base || "";
  $("f-model").value = s.model || "";
  $("f-key").value = "";
  const petCb = $("f-pet");
  if (petCb) petCb.checked = petEnabled();
  $("f-hint").textContent = s.keyless
    ? `Бесплатно, без ключа: ${s.model}. Если вставить свой ключ — будет заметно быстрее.`
    : `Готово. Провайдер: ${s.provider}, модель: ${s.model}. Папка: ${s.workdir}`;
  const limits = Object.entries(s.limits || {});
  if (limits.length) {
    $("f-hint").textContent +=
      ". Лимит: " + limits.map(([n, t]) => `${n} — ещё ${t}`).join("; ");
  }
  $("sheet").classList.remove("hidden");
  $("scrim").classList.remove("hidden");
  loadFound();
  loadKeys();
  loadSkills();
}

async function loadFound() {
  const box = $("found");
  const hint = $("found-hint");
  box.innerHTML = "";
  try {
    const { sources } = await (await fetch("/api/providers")).json();
    hint.style.display = sources.length ? "" : "none";
    sources.forEach((src) => {
      const b = document.createElement("button");
      b.className = "chip" + (src.active ? " active" : "");
      b.textContent = src.keyless ? `${src.name}${src.active ? " ✓" : ""}` : `${src.name} ·${src.tail}${src.active ? " ✓" : ""}`;
      b.title = src.models.join(", ");
      b.onclick = async () => {
        await fetch("/api/config", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ use: src.id }),
        });
        closeSettings();
        refreshSubtitle();
      };
      box.appendChild(b);
    });
  } catch {
    hint.style.display = "none";
  }
}

function closeSettings() {
  $("sheet").classList.add("hidden");
  $("scrim").classList.add("hidden");
}

async function saveSettings() {
  const body = { base: $("f-base").value.trim(), model: $("f-model").value.trim() };
  if ($("f-key").value.trim()) body.key = $("f-key").value.trim();
  const petCb = $("f-pet");
  localStorage.setItem("ccweb.pet", petCb && petCb.checked ? "on" : "off");
  applyPetSetting();
  await fetch("/api/config", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  closeSettings();
  refreshSubtitle();
}

async function refreshSubtitle() {
  try {
    const s = await (await fetch("/api/state")).json();
    const name = s.provider || s.model;
    $("subtitle").textContent = `${name} · ${s.workdir.split("/").pop()}`;
  } catch {}
}

// ─────────── API-ключи ───────────

function fmtKeyTime(ms) {
  if (!ms) return "бессрочно";
  const d = new Date(ms);
  return d.toLocaleDateString("ru-RU");
}

async function loadKeys() {
  const box = $("k-list");
  if (!box) return;
  try {
    const data = await (await fetch("/api/keys")).json();
    const keys = data.keys || [];
    if (!keys.length) {
      box.innerHTML = '<span class="hint">Ключей пока нет.</span>';
      return;
    }
    box.innerHTML = keys.map((k) => {
      const exp = k.status === "expired"
        ? '<span style="color:#f2b8b5">истёк</span>'
        : (k.expires_at ? `до ${fmtKeyTime(k.expires_at)}` : "бессрочно");
      return `<div style="display:flex;gap:8px;align-items:center;justify-content:space-between;padding:10px 12px;border-radius:14px;background:var(--surface-container-high,#2b2930)">
        <div style="min-width:0">
          <div style="font:500 0.9rem/1.3 system-ui">${escapeHtml(k.name || "ключ")}</div>
          <div class="hint" style="margin:2px 0 0">${escapeHtml(k.preview || "")} · ${exp}</div>
        </div>
        <button class="btn-text" data-del="${escapeHtml(k.id)}" style="padding:8px 10px">Удалить</button>
      </div>`;
    }).join("");
    box.querySelectorAll("[data-del]").forEach((b) => {
      b.onclick = async () => {
        await fetch("/api/keys/delete", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({id: b.dataset.del}) });
        loadKeys();
      };
    });
  } catch (e) {
    box.innerHTML = '<span class="hint">Не удалось загрузить ключи.</span>';
  }
}

async function createKey() {
  const name = $("k-name").value.trim() || "ключ";
  const days = $("k-days").value;
  const r = await fetch("/api/keys", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({name, days}) });
  const data = await r.json();
  const out = $("k-new");
  if (data.item && data.item.key) {
    out.style.display = "block";
    out.textContent = "Ключ (сохрани, он показывается один раз): " + data.item.key;
    $("k-name").value = "";
    loadKeys();
  } else {
    out.style.display = "block";
    out.textContent = "Ошибка: " + (data.error || "не удалось создать");
  }
}

// ─────────── скиллы (.skill) ───────────

async function loadSkills() {
  const box = $("skill-list");
  if (!box) return;
  try {
    const data = await (await fetch("/api/skills")).json();
    const skills = data.skills || [];
    if (!skills.length) {
      box.innerHTML = '<span class="hint">Скиллов пока нет.</span>';
      return;
    }
    box.innerHTML = skills.map((s) => `
      <div style="display:flex;gap:8px;align-items:center;justify-content:space-between;padding:10px 12px;border-radius:14px;background:var(--surface-container-high,#2b2930)">
        <div style="min-width:0">
          <div style="font:500 0.9rem/1.3 system-ui">${escapeHtml(s.name || s.id)}</div>
          <div class="hint" style="margin:2px 0 0">${escapeHtml(s.description || "без описания")} · файлов: ${s.files || 0}</div>
        </div>
        <button class="btn-text" data-skill-del="${escapeHtml(s.id)}" style="padding:8px 10px">Удалить</button>
      </div>`).join("");
    box.querySelectorAll("[data-skill-del]").forEach((b) => {
      b.onclick = async () => {
        await fetch("/api/skills/delete", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ id: b.dataset.skillDel }),
        });
        loadSkills();
      };
    });
  } catch (e) {
    box.innerHTML = '<span class="hint">Не удалось загрузить скиллы.</span>';
  }
}

async function installSkill() {
  const inp = $("skill-file");
  const out = $("skill-new");
  if (!inp || !out) return;
  const file = inp.files && inp.files[0];
  if (!file) {
    out.style.display = "block";
    out.textContent = "Выбери файл .skill";
    return;
  }
  out.style.display = "block";
  out.textContent = "Устанавливаю…";
  try {
    const r = await fetch("/api/skills/install?name=" + encodeURIComponent(file.name), {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
    });
    const data = await r.json();
    if (data.ok && data.skill) {
      out.textContent = "Установлен скилл: " + (data.skill.name || data.skill.id);
      inp.value = "";
      loadSkills();
    } else {
      out.textContent = "Ошибка: " + (data.error || "не удалось установить");
    }
  } catch (e) {
    out.textContent = "Ошибка: " + e.message;
  }
}

// ─────────── события ───────────

btnSend.onclick = send;
btnStop.onclick = stop;
$("btn-new").onclick = newChat;
$("btn-settings").onclick = openSettings;
$("btn-cancel").onclick = closeSettings;
$("scrim").onclick = closeSettings;
$("btn-save").onclick = saveSettings;
const btnKeyCreate = $("btn-key-create");
if (btnKeyCreate) btnKeyCreate.onclick = createKey;
const btnSkillUpload = $("btn-skill-upload");
if (btnSkillUpload) btnSkillUpload.onclick = installSkill;

document.querySelectorAll("#suggestions .chip").forEach((b) => {
  b.onclick = () => {
    input.value = b.dataset.text;
    send();
  };
});

document.querySelectorAll("#presets .chip").forEach((b) => {
  b.onclick = () => {
    $("f-base").value = b.dataset.base;
    $("f-model").value = b.dataset.model;
  };
});

input.addEventListener("input", () => {
  input.style.height = "auto";
  input.style.height = Math.min(input.scrollHeight, 160) + "px";
});

input.addEventListener("keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    send();
  }
});

refreshSubtitle();
applyPetSetting();
if (petEnabled()) Pet.idle();
