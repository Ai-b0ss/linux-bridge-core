# FF Linux Bridge v3 (Level 2)

Автономный, без внешних pip-зависимостей мост для управления Linux-машиной (VPS или локальный ПК за NAT) из AI-агентов (Gemini / Claude / MCP) через локальный HTTP RPC или **Cloudflare Worker** без белого IP.

> **Zero external Python dependencies** — чистый Python 3.10+ stdlib (включая встроенный RFC 6455 WebSocket + Chrome DevTools Protocol клиент, без скачивания 300 MB Playwright).

---

## Что умеет (42 операции, Level 1 + Level 2)

- **Система и шелл (12):** `ping`, `capabilities`, `device_status`, `system_info`, `env_info` (секреты автоматически редактируются), `run_shell` (процесс-группы + чистое убийство по таймауту), `run_code` (`python`, `bash`, `node`), `process_list`, `process_kill`, `service_status`, `batch` (до 16 операций за один вызов), `request_status`.
- **Файлы (12):** `read_file` (строки / binary), `write_file` (атомарная запись + `expected_sha256` lock), `patch_file` / `edit_file`, `delete_file`, `list_dir`, `make_dir`, `move_path`, `copy_path`, `file_info`, `find_files`, `search_text` + опциональная песочница `FF_LINUX_WORKSPACE_ROOT`.
- **Браузер по CDP — Level 2 (18):** `browser_launch` (headless на сервере или с окном на десктопе, автопоиск `chromium` / `google-chrome` / `brave-browser`), `browser_connect` (подключение к уже открытому Chrome на `127.0.0.1:9222`), `browser_status`, `browser_close`, `browser_tabs`, `browser_open`, `browser_close_tab`, `browser_navigate`, `browser_eval`, `browser_text`, `browser_snapshot` (DOM-карта интерактивных элементов + CSS-селекторы + координаты), `browser_click`, `browser_type` (через `Input.insertText` для React/Vue/Angular), `browser_wait`, `browser_screenshot`, `browser_cookies`, `browser_upload`, `browser_pdf`.

---

## Часть 1. Быстрая установка Linux Bridge (локально / на VPS)

Требования: **Linux**, **Python 3.10+**, опционально `chromium` или `google-chrome` для браузерных операций.

```bash
git clone https://github.com/Ai-b0ss/linux-bridge-core.git
cd linux-bridge-core
chmod +x install.sh
./install.sh
```

Скрипт `install.sh` автоматически:
1. Проверит Python 3.10+.
2. Сгенерирует секрет RPC (`~/.config/ff-linux-bridge/rpc-secret.txt`, права `0600`).
3. Создаст конфиг `~/.config/ff-linux-bridge/bridge.env`.
4. Поставит и запустит `systemd --user` сервис `ff-linux-bridge.service` на `http://127.0.0.1:39073/rpc`.

Проверка:
```bash
curl -s http://127.0.0.1:39073/health
```

Если `systemd --user` недоступен (например, внутри Docker-контейнера):
```bash
python3 -m ff_linux_bridge.server --port 39073
```

### Подключение к залогиненному Chrome на десктопе
Если нужно работать не в чистом headless-браузере, а в своём Chrome с сессиями:
1. Запустите Chrome с флагом отладки только на loopback:
   ```bash
   google-chrome --remote-debugging-port=9222 --remote-debugging-address=127.0.0.1
   ```
2. Вызовите операцию `browser_connect` с `{ "endpoint": "http://127.0.0.1:9222" }`.

---

## Часть 2. Подключение из интернета без белого IP (Cloudflare Worker + Flight Controller)

Чтобы управлять Linux-машиной за домашним/офисным NAT из Gemini, Claude или любого MCP-клиента, поднимите **свой** Cloudflare Worker из папки [`cloudflare-worker/`](./cloudflare-worker/).

Конфигурация и исходники воркера лежат в [`cloudflare-worker/`](./cloudflare-worker/). Пошаговый чеклист:

### 1. Деплой Cloudflare Worker (один раз)
Требуется Node.js 18+ и бесплатный аккаунт Cloudflare.
```bash
cd cloudflare-worker
npm install
npx wrangler login

# Создайте KV namespace для OAuth-токенов
npx wrangler kv namespace create OAUTH_KV
```
Скопируйте `wrangler.jsonc.example` в `wrangler.jsonc`, впишите полученный `id` в `[[kv_namespaces]]` и задеплойте:
```bash
cp wrangler.jsonc.example wrangler.jsonc
# отредактируйте id KV в wrangler.jsonc
npx wrangler deploy
```

### 2. Задайте секреты Worker (придумайте свои длинные случайные строки)
```bash
npx wrangler secret put DEVICE_TOKEN     # токен авторизации WebSocket-агента
npx wrangler secret put AUTH_PASSWORD    # пароль для OAuth-экрана при подключении MCP
npx wrangler secret put COOKIE_SECRET    # случайная строка 32+ символа для подписи cookie
```

### 3. Подключите Linux-машину к Worker
Сохраните тот же `DEVICE_TOKEN` в файл с правами `0600`:
```bash
printf '%s\n' '<ВАШ_DEVICE_TOKEN>' > ~/.config/ff-linux-bridge/device-token.txt
chmod 600 ~/.config/ff-linux-bridge/device-token.txt
```

Создайте `~/.config/ff-linux-bridge/cf-agent.env`:
```bash
FF_MCP_BASE=https://<ваш-воркер>.<ваш-субдомен>.workers.dev
FF_DEVICE_NAME=my-linux-box
FF_DEVICE_TOKEN_FILE=/home/<user>/.config/ff-linux-bridge/device-token.txt
FF_RPC_SECRET_FILE=/home/<user>/.config/ff-linux-bridge/rpc-secret.txt
FF_RPC_URL=http://127.0.0.1:39073/rpc
```

Запустите агент вручную для проверки:
```bash
cd cloudflare-worker
set -a && source ~/.config/ff-linux-bridge/cf-agent.env && set +a
node agent/cf-bridge-agent.mjs
```

Или поставьте его автозапуском через `systemd --user`:
```bash
REPO_ROOT="$(pwd)"
sed "s|__REPO_ROOT__|$REPO_ROOT|g" systemd/ff-linux-cf-agent.service > ~/.config/systemd/user/ff-linux-cf-agent.service
systemctl --user daemon-reload
systemctl --user enable --now ff-linux-cf-agent.service
systemctl --user status ff-linux-cf-agent.service
```

### 4. Подключение MCP-клиента (Gemini / Claude / др.)
Добавьте удалённый MCP-сервер:
- **URL:** `https://<ваш-воркер>.<ваш-субдомен>.workers.dev/mcp`
- Пройдите OAuth-авторизацию (введите `AUTH_PASSWORD`).
- Вызовите `device_status` или `bridge_call(op="capabilities")` — увидите вашу Linux-машину и все 42 операции.

---

## Тестирование

### Python + живой Chromium CDP E2E
```bash
python3 -m unittest discover -s tests -v
```

### Cloudflare Worker + FlightController + WebSocket Agent E2E
```bash
cd cloudflare-worker
npm install
npm run test:contract
```

## Безопасность
- RPC-сервер по умолчанию слушает **только** `127.0.0.1` (отказывается биндиться наружу без явного `--allow-non-loopback`).
- Авторизация по `X-FF3-Key` в constant-time (`hmac.compare_digest`), секреты хранятся с правами `0600`.
- CDP-подключения ограничены loopback (`127.0.0.1` / `localhost`).
- Для ограничения файловых операций одной директорией задайте `FF_LINUX_WORKSPACE_ROOT=/path/to/workspace` в `bridge.env`.

## VPN-Free GitHub Issues Transport (`ff-win-github-comment-v5`)

Full Linux port of the Yan Bridge / Brother Bridge GitHub Issues transport (`github_transport/`). Uses zero external Python dependencies (`fcntl.flock`, `/proc/<pid>/stat`, SQLite WAL idempotency journal, ETag 304 polling, in-place result replacement, fast result cache, and automatic inbox rotation).

```bash
git clone https://github.com/Ai-b0ss/linux-bridge-core.git ~/linux-bridge-core
cd ~/linux-bridge-core
./install-github-transport.sh \
  --repo Ai-b0ss/<private-support-repo> \
  --issue 1 \
  --device <DEVICE-NAME> \
  --allowed-senders Ai-b0ss \
  --token <GITHUB_PAT>
```

If `gh auth login` is already configured on the Linux machine, `--token` can be omitted.
