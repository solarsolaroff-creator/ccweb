# ccweb

Свой агент для кода в браузере. Один файл на Python, интерфейс на чистом CSS —
Material You, без сборки и без npm.

🇷🇺 Свой Claude Code в браузере: агент с инструментами, Material You, пиксельный
питомец, стрим. Один Python-файл. Docker, Railway.

🇺🇸 Your own Claude Code in the browser: tool-using agent, Material You, pixel
pet, streaming. One Python file. Docker, Railway.

## Деплой на Railway

Развёрнуто: https://ccweb-production-a936ebd0.up.railway.app/ (вход по `?t=CCWEB_TOKEN`)

1. **New Project → Deploy from GitHub repo** — выбрать этот репозиторий.
   Dockerfile подхватится автоматически.
2. **Variables**:
   - `CCWEB_TOKEN` — пароль доступа. Обязателен: иначе любой сможет выполнять
     команды на сервере. Вход: `https://адрес/?t=ПАРОЛЬ`
   - `CCWEB_WORKDIR=/data` — папка, в которой работает агент
   - по желанию свой ключ: `CCWEB_API_BASE`, `CCWEB_API_KEY`, `CCWEB_MODEL`
3. **Volumes → Add** — смонтировать в `/data`, иначе файлы и сессии пропадут
   при перезапуске.
4. **Settings → Networking → Generate Domain**.

Проверка живости: `/health` (открыт без пароля).

## ccapp (приложение)

**Android.** Готовый APK собирается в GitHub Actions: вкладка **Actions →
Android APK → Run workflow**. Через пару минут в разделе Artifacts появится
`ccapp-apk` (`ccapp.apk`). Поставь его на телефон, при первом запуске вставь
адрес своего ccweb и пароль. Адрес сменить можно клавишей «меню» или
долгим нажатием «Назад» — откроется то же окно ввода.

Сборка без подписи (debug), поэтому Android попросит разрешить установку из
неизвестного источника — это нормально.

**Windows, macOS, Android.** Приложение ставится прямо из браузера:
Chrome / Edge → «Установить приложение» (или «Добавить на главный экран»).
Работает как обычное окно, без адресной строки, и открывается оффлайн-оболочка.

**iPhone / iPad.** Ставится так же: Safari → «Поделиться» → «На экран
«Домой»». Отдельный файл в App Store требует аккаунт Apple Developer
(99 $/год) и подпись — без него никак.


Без своего ключа можно использовать бесплатный провайдер (LLM7). Для стабильной
работы лучше подключить свой OpenAI-совместимый API.

## Локальный запуск

```sh
python3 server.py
```

Без `PORT` сервер слушает только localhost; порт задаётся `CCWEB_PORT`
(по умолчанию 8777) или `PORT`.

Ключ не обязателен. Модель и провайдер выбираются в приложении: шестерёнка →
«Найдено на телефоне» или свой адрес/ключ/модель.

## Свой API (через backend)

ccweb сам отдаёт OpenAI-совместимый API — можно подключать его как провайдера
в других клиентах (один ключ, а внутри цепочка моделей с автопереключением):

```sh
curl https://адрес/v1/chat/completions \
  -H "Authorization: Bearer ВАШ_CCWEB_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"model":"auto","messages":[{"role":"user","content":"привет"}]}'
```

- `GET /v1/models` — список доступных моделей
- `model: "auto"` — ccweb сам выберет рабочий провайдер
- Защита: `CCWEB_TOKEN` или выданный API-ключ (Bearer / `?t=`)
- Ключи можно создавать в настройках: на **7 дней**, **90 дней** или **бессрочно**

## Модель

Любой OpenAI-совместимый API. Порядок перебора: выбранный провайдер → своя
модель → остальные найденные → бесплатные без ключа. На лимитах (`429`/`402`)
агент либо ждёт сколько просит провайдер, либо молча переключается на
следующего. В настройках видно, сколько осталось до сброса лимита.

Через переменные окружения:

```sh
CCWEB_API_BASE=https://openrouter.ai/api/v1 \
CCWEB_API_KEY=sk-... \
CCWEB_MODEL=deepseek/deepseek-chat \
CCWEB_WORKDIR=/путь/к/проекту \
python3 server.py
```

## Что умеет

Агент работает в указанной папке и умеет: `bash`, `read`, `write`, `edit`,
`grep`, `glob`. Все вызовы видны в чате, вывод можно раскрыть.

Защита: агент не выходит за пределы папки проекта.

## Файлы

```
server.py       цикл агента, инструменты, HTTP и SSE
web/index.html  разметка
web/style.css   Material You, светлая и тёмная тема
web/app.js      клиент: стрим, markdown, настройки
web/pet/        пиксельный питомец, GIF-наборы
Dockerfile      образ для хостинга
railway.json    настройки Railway
```

Сессии лежат в `~/.ccweb/sessions/`, настройки — в `~/.ccweb/config.json`
(на хостинге — в `CCWEB_STORE`).

## Версия для ПК (desktop)

В репозитории есть десктоп-обёртка на Electron (`pc/`) — отдельное окно с ccweb.

- Локально: `cd pc && npm install && npm start`
- Сборка установщиков: GitHub Actions workflow **PC build** (`.github/workflows/pc.yml`) собирает Windows/Linux/mac артефакты.
- Адрес сервера можно сменить в меню `ccweb → Сменить адрес сервера`.

Для быстрого локального запуска без Electron: `start-pc.sh` (Linux/mac) или `start-pc.bat` (Windows).

## Android

В `android/` лежит WebView-обёртка (ccapp). APK собирается GitHub Actions workflow **Android APK**.
По умолчанию открывает развёрнутый ccweb; адрес сервера можно сменить долгим нажатием кнопки «Назад».


## Скиллы (.skill)

В настройках (шестерёнка) есть раздел **Скиллы (.skill)**:
- загрузи `.skill` — это zip-архив с `SKILL.md` (YAML frontmatter `name`/`description` + инструкции) и дополнительными файлами, либо просто markdown-файл;
- скилл сохраняется в `~/.ccweb/skills/<id>/` (на хостинге — в `CCWEB_STORE/skills/`);
- установленные скиллы автоматически добавляются в системный промпт агента: он видит название/описание и при подходящей задаче читает `SKILL.md` и следует инструкциям;
- скилл можно удалить там же в настройках.

API: `GET /api/skills`, `POST /api/skills/install?name=файл.skill` (тело — файл), `POST /api/skills/delete` `{"id":"..."}`.
