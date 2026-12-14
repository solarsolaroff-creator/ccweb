# ccweb

Свой агент для кода в браузере. Один файл на Python, интерфейс на чистом CSS —
Material You, без сборки и без npm.

🇷🇺 Свой Claude Code в браузере: агент с инструментами, Material You, пиксельный
питомец, стрим. Один Python-файл. Docker, Railway.

🇺🇸 Your own Claude Code in the browser: tool-using agent, Material You, pixel
pet, streaming. One Python file. Docker, Railway.

## Деплой на Railway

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

Без ключа работает бесплатная модель (Pollinations, примерно 1 запрос в 45
секунд). Модели OpenCode Free подхватываются с устройства автоматически.

## Локальный запуск

```sh
python3 server.py
```

Без `PORT` сервер слушает только localhost; порт задаётся `CCWEB_PORT`
(по умолчанию 8777) или `PORT`.

Ключ не обязателен. Модель и провайдер выбираются в приложении: шестерёнка →
«Найдено на телефоне» или свой адрес/ключ/модель.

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
