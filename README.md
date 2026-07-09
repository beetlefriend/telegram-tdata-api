# telegram-tdata-api

A multi-account Telegram REST API and CLI that authenticates using **portable tdata sessions** (Telegram Desktop session files), converted to Telethon clients via [opentele-ng](https://pypi.org/project/opentele-ng/).

Also includes a Bot API manager and a unified slash-command router for both user accounts and bots.

## Features

- Load one or many Telegram user accounts from `tdata` folders
- REST API (FastAPI) with OpenAPI docs at `/docs`
- Interactive terminal client for manual testing
- Per-account SOCKS/HTTP proxy support
- Bot registration and raw Bot API passthrough
- Zip import for batch account onboarding

## Requirements

- Python 3.11+
- Your own Telegram `tdata` folder(s) or `.zip` archives

## Quick start

```bash
git clone <your-repo-url>
cd telegram-tdata-api
python -m venv .venv
.venv\Scripts\activate        # Windows
# source .venv/bin/activate   # macOS/Linux
pip install -r requirements.txt
```

### Option A: portable Telegram Desktop layout

Place a logged-in `tdata/` folder in the project root. It will be discovered as account id `local`.

```
telegram-tdata-api/
  tdata/
    key_datas
    ...
```

### Option B: import a zip archive

Expected zip layout:

```
{account_id}/
  tdata/
    key_datas
    ...
```

```bash
python import_accounts.py --zip path/to/account.zip
# or batch import:
python import_accounts.py --directory path/to/zips/
```

Imported accounts land in `accounts/{account_id}/tdata/`.

## Run the API

```bash
python api.py
```

Default bind: `http://127.0.0.1:8790` — override with `API_HOST` / `API_PORT` in `.env`.

### Example requests

```bash
# List accounts
curl http://127.0.0.1:8790/accounts

# Set active account
curl -X POST http://127.0.0.1:8790/accounts/active/local

# Get profile
curl http://127.0.0.1:8790/accounts/local/me

# Send a message
curl -X POST http://127.0.0.1:8790/accounts/local/send \
  -H "Content-Type: application/json" \
  -d '{"peer": "@username", "text": "hello"}'

# Unified command router
curl -X POST http://127.0.0.1:8790/command \
  -H "Content-Type: application/json" \
  -d '{"command": "/dialogs", "account_id": "local", "args": ["10"]}'
```

## Interactive CLI

```bash
python interactive_telegram.py
python interactive_telegram.py --account local
python interactive_telegram.py --list-accounts
python interactive_telegram.py -- tg://resolve?domain=telegram
```

## Configuration

Copy `.env.example` to `.env` and adjust as needed.

| Variable | Default | Description |
|----------|---------|-------------|
| `TELEGRAM_API_ID` | `2040` | Telegram API id (Telegram Desktop default) |
| `TELEGRAM_API_HASH` | *(desktop default)* | Telegram API hash |
| `API_HOST` | `127.0.0.1` | REST API bind host |
| `API_PORT` | `8790` | REST API bind port |
| `TELEGRAM_DESKTOP_EXE` | *(empty)* | Optional path to Telegram Desktop executable |

You can register your own credentials at [my.telegram.org](https://my.telegram.org).

## Proxies

Per-account proxy (stored in `accounts/manifest.json`):

```bash
curl -X PUT http://127.0.0.1:8790/accounts/local/network \
  -H "Content-Type: application/json" \
  -d '{"proxy": "socks5://user:pass@host:1080"}'
```

Or copy `accounts/proxy_pool.example.json` to `accounts/proxy_pool.json` and run:

```bash
curl -X POST http://127.0.0.1:8790/accounts/proxy-pool/apply
```

## Bots

Register a bot token via API or copy `accounts/bots.example.json` to `accounts/bots.json`:

```bash
curl -X POST http://127.0.0.1:8790/bots \
  -H "Content-Type: application/json" \
  -d '{"name": "mybot", "token": "YOUR_BOT_TOKEN", "label": "My Bot"}'
```

## Project layout

```
telegram-tdata-api/
├── api.py                  # FastAPI server
├── telegram_service.py     # Account pool, bots, command router
├── account_manager.py      # tdata discovery, import, manifest
├── network_profile.py      # Proxy parsing
├── interactive_telegram.py # Terminal UI
├── import_accounts.py      # Zip import CLI
├── config.py               # Environment config
└── accounts/               # Runtime data (gitignored)
    ├── manifest.json       # auto-generated account metadata
    ├── active.json         # currently selected account
    ├── bots.json           # registered bot tokens
    ├── sessions/           # Telethon session files
    └── imports/            # uploaded zip archives
```

## Security

**tdata folders are full session credentials.** Anyone with your `tdata` can access your Telegram account. Never commit:

- `tdata/` directories
- `accounts/*/tdata/`
- `accounts/sessions/`
- `accounts/manifest.json`, `bots.json`, `proxy_pool.json`

The included `.gitignore` blocks these paths. Run the API on `127.0.0.1` unless you add your own authentication layer.

## API endpoints (summary)

| Method | Path | Description |
|--------|------|-------------|
| GET | `/accounts` | List discovered accounts |
| POST | `/accounts/import` | Upload a tdata zip |
| POST | `/accounts/import-directory` | Import zips from server path |
| PUT | `/accounts/{id}/network` | Set proxy / user agent |
| POST | `/accounts/active/{id}` | Set active account |
| GET | `/accounts/{id}/me` | Profile info |
| GET | `/accounts/{id}/dialogs` | List dialogs |
| GET | `/accounts/{id}/messages` | Read messages |
| POST | `/accounts/{id}/send` | Send message |
| POST | `/command` | Slash-command router |
| GET/POST | `/bots` | List / register bots |

Full interactive docs: `http://127.0.0.1:8790/docs`

## License

MIT — see [LICENSE](LICENSE).