const { app, BrowserWindow, Menu, dialog, shell, ipcMain } = require('electron');
const path = require('path');
const fs = require('fs');

const DEFAULT_URL = process.env.CCWEB_URL || 'https://ccweb-production-a936ebd0.up.railway.app';
const CONFIG_PATH = path.join(app.getPath('userData'), 'config.json');

function loadConfig() {
  try { return JSON.parse(fs.readFileSync(CONFIG_PATH, 'utf8')); } catch { return {}; }
}
function saveConfig(cfg) {
  fs.mkdirSync(path.dirname(CONFIG_PATH), { recursive: true });
  fs.writeFileSync(CONFIG_PATH, JSON.stringify(cfg, null, 2));
}
function normalizeUrl(raw) {
  let s = String(raw || '').trim();
  if (!s) return null;
  if (!/^https?:\/\//i.test(s)) s = 'https://' + s;
  s = s.replace(/\/+$/, '');
  return /^https?:\/\/[^\s/]+/.test(s) ? s : null;
}
function currentUrl() {
  return normalizeUrl(loadConfig().url) || DEFAULT_URL;
}

let mainWin;
function createWindow() {
  const win = new BrowserWindow({
    width: 1280,
    height: 860,
    backgroundColor: '#141218',
    title: 'ccweb',
    webPreferences: {
      preload: path.join(__dirname, 'preload.js'),
      contextIsolation: true,
      nodeIntegration: false,
    }
  });
  mainWin = win;

  const menu = Menu.buildFromTemplate([
    {
      label: 'ccweb',
      submenu: [
        { label: 'Перезагрузить', accelerator: 'CmdOrCtrl+R', click: () => win.webContents.reload() },
        { label: 'Сменить адрес сервера', accelerator: 'CmdOrCtrl+,', click: () => openSettings() },
        { label: 'Открыть папку настроек', click: () => shell.openPath(app.getPath('userData')) },
        { type: 'separator' },
        { role: 'quit', label: 'Выход' }
      ]
    },
    { label: 'Вид', submenu: [{ role: 'toggleDevTools', label: 'DevTools' }, { role: 'togglefullscreen', label: 'Полный экран' }, { role: 'resetZoom', label: 'Масштаб 100%' }, { role: 'zoomIn', label: 'Увеличить' }, { role: 'zoomOut', label: 'Уменьшить' }] }
  ]);
  Menu.setApplicationMenu(menu);

  win.webContents.setWindowOpenHandler(({ url }) => {
    shell.openExternal(url);
    return { action: 'deny' };
  });

  win.loadURL(currentUrl());
}

function openSettings() {
  const win = new BrowserWindow({
    width: 560,
    height: 280,
    parent: mainWin,
    modal: true,
    resizable: false,
    backgroundColor: '#141218',
    title: 'Адрес ccweb',
    webPreferences: { nodeIntegration: true, contextIsolation: false }
  });
  const current = currentUrl();
  const html = `<!doctype html><meta charset="utf-8"><style>
  body{margin:0;font:16px system-ui;background:#141218;color:#e6e0e9;padding:24px}
  h3{margin:0 0 8px;font-size:20px} p{margin:0 0 14px;color:#cac4d0;font-size:14px}
  input{width:100%;box-sizing:border-box;padding:14px;border-radius:14px;border:1px solid #49454f;background:#211f26;color:#e6e0e9;font-size:15px;outline:none}
  .row{display:flex;gap:10px;justify-content:flex-end;margin-top:18px}
  button{padding:10px 18px;border-radius:999px;border:0;font-size:14px;cursor:pointer}
  .ghost{background:transparent;color:#d0bcff} .fill{background:#d0bcff;color:#381e72}
  </style>
  <h3>Адрес ccweb</h3>
  <p>Укажи адрес сервера ccweb (локальный или Railway).</p>
  <input id="u" value="${current.replace(/"/g,'&quot;')}" placeholder="https://...">
  <div class="row"><button class="ghost" onclick="window.close()">Отмена</button><button class="fill" id="ok">Сохранить</button></div>
  <script>
  const {ipcRenderer}=require('electron');
  document.getElementById('ok').onclick=()=>ipcRenderer.send('save-url', document.getElementById('u').value);
  document.getElementById('u').addEventListener('keydown',e=>{if(e.key==='Enter')document.getElementById('ok').click()});
  </script>`;
  win.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(html));
}

ipcMain.on('save-url', (e, raw) => {
  const url = normalizeUrl(raw);
  if (!url) { dialog.showErrorBox('ccweb', 'Нужен адрес вида https://...'); return; }
  saveConfig({ ...loadConfig(), url });
  if (mainWin) mainWin.loadURL(url);
  const w = BrowserWindow.fromWebContents(e.sender);
  if (w) w.close();
});

app.whenReady().then(() => {
  createWindow();
  app.on('activate', () => { if (BrowserWindow.getAllWindows().length === 0) createWindow(); });
});
app.on('window-all-closed', () => { if (process.platform !== 'darwin') app.quit(); });
