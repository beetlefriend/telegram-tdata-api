#!/usr/bin/env python3
"""REST API for Telegram user accounts loaded from tdata + bot commands."""

from __future__ import annotations

import shutil
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Optional

import uvicorn
from account_manager import (
    apply_proxy_pool,
    discover_accounts,
    get_active_account_id,
    import_account_zip,
    import_accounts_from_directory,
    probe_profile,
    resolve_account,
    set_active_account_id,
    update_account_network,
)
from config import API_HOST, API_PORT, IMPORTS_DIR
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
from telegram_service import service


@asynccontextmanager
async def lifespan(app: FastAPI):
    yield
    await service.shutdown()


app = FastAPI(
    title="Telegram tdata API",
    description="Multi-account Telegram REST API using portable tdata sessions",
    version="1.0.0",
    lifespan=lifespan,
)


class SendMessageRequest(BaseModel):
    peer: str = Field(..., description="Username, phone, or chat id")
    text: str


class CommandRequest(BaseModel):
    command: str = Field(..., description="Slash command, e.g. /dialogs or dialogs")
    args: list[str] = Field(default_factory=list)
    account_id: Optional[str] = Field(None, description="User account id")
    bot_name: Optional[str] = Field(None, description="Bot name from /bots")


class BotRegisterRequest(BaseModel):
    name: str
    token: str
    label: str = ""


class BotSendRequest(BaseModel):
    chat_id: str | int
    text: str
    parse_mode: Optional[str] = None


class BotApiRequest(BaseModel):
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class AccountNetworkRequest(BaseModel):
    proxy: Optional[str] = Field(None, description="socks5://user:pass@host:port or http://...")
    user_agent: Optional[str] = Field(None, description="Optional custom user agent")
    clear_proxy: bool = False
    clear_user_agent: bool = False


class ImportDirectoryRequest(BaseModel):
    directory: str = Field(..., description="Path to a folder containing .zip archives")
    source: str = Field("", description="Optional label stored in manifest")


@app.get("/")
async def root():
    return {
        "service": "telegram-tdata-api",
        "docs": "/docs",
        "endpoints": {
            "accounts": "/accounts",
            "import_zip": "POST /accounts/import",
            "import_directory": "POST /accounts/import-directory",
            "account_network": "PUT /accounts/{id}/network",
            "proxy_pool": "POST /accounts/proxy-pool/apply",
            "bots": "/bots",
            "command": "POST /command",
            "active": "/accounts/active",
        },
    }


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/accounts")
async def list_accounts():
    active = get_active_account_id()
    accounts = []
    for acct in discover_accounts():
        accounts.append({
            "id": acct.id,
            "label": acct.label,
            "active": acct.id == active,
            "tdata": str(acct.tdata_dir.name),
            "has_proxy": bool(acct.proxy),
            "proxy": acct.proxy_masked,
            "has_custom_ua": bool(acct.user_agent),
        })
    return {"active": active, "accounts": accounts}


@app.get("/accounts/active")
async def get_active():
    return {"active": get_active_account_id()}


@app.put("/accounts/{account_id}/network")
async def set_account_network(account_id: str, body: AccountNetworkRequest):
    try:
        profile = update_account_network(
            account_id,
            proxy=body.proxy,
            user_agent=body.user_agent,
            clear_proxy=body.clear_proxy,
            clear_user_agent=body.clear_user_agent,
        )
        return {
            "ok": True,
            "id": profile.id,
            "has_proxy": bool(profile.proxy),
            "proxy": profile.proxy_masked,
            "has_custom_ua": bool(profile.user_agent),
        }
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/proxy-pool/apply")
async def apply_account_proxy_pool():
    from config import ACCOUNTS_DIR

    pool = ACCOUNTS_DIR / "proxy_pool.json"
    if not pool.exists():
        raise HTTPException(404, f"Missing {pool}. Copy accounts/proxy_pool.example.json to proxy_pool.json.")
    try:
        return apply_proxy_pool(pool)
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/import")
async def import_account_archive(file: UploadFile = File(...)):
    """Upload a tdata .zip archive and register the account."""
    if not file.filename or not file.filename.lower().endswith(".zip"):
        raise HTTPException(400, "Upload a .zip file")

    IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
    dest = IMPORTS_DIR / Path(file.filename).name
    try:
        with dest.open("wb") as out:
            shutil.copyfileobj(file.file, out)
        account_id = import_account_zip(dest, copy_to_imports=False)
        profile = resolve_account(account_id)
        return {
            "ok": True,
            "account_id": account_id,
            "label": profile.label,
            "tdata_dir": str(profile.tdata_dir),
        }
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/import-directory")
async def import_account_directory(body: ImportDirectoryRequest):
    """Import every .zip in a local directory (server-side path)."""
    try:
        return import_accounts_from_directory(Path(body.directory), source=body.source)
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/active/{account_id}")
async def set_active(account_id: str):
    try:
        set_active_account_id(account_id)
        client, profile = await service.pool.get_client(account_id)
        me = await client.get_me()
        return {"ok": True, "active": profile.id, "name": me.first_name}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/accounts/{account_id}")
async def get_account(account_id: str):
    try:
        return await probe_profile(
            next(a for a in discover_accounts() if a.id == account_id)
        )
    except StopIteration:
        raise HTTPException(404, f"Account '{account_id}' not found")
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/accounts/{account_id}/me")
async def account_me(account_id: str):
    try:
        client, profile = await service.pool.get_client(account_id)
        me = await client.get_me()
        return {
            "account_id": profile.id,
            "label": profile.label,
            "user_id": me.id,
            "first_name": me.first_name,
            "last_name": me.last_name,
            "username": me.username,
            "phone": me.phone,
        }
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/accounts/{account_id}/dialogs")
async def account_dialogs(account_id: str, limit: int = Query(20, ge=1, le=100)):
    try:
        client, profile = await service.pool.get_client(account_id)
        dialogs = []
        async for d in client.iter_dialogs(limit=limit):
            dialogs.append({
                "id": d.id,
                "name": d.name,
                "unread": d.unread_count,
            })
        return {"account_id": profile.id, "dialogs": dialogs}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/accounts/{account_id}/messages")
async def account_messages(
    account_id: str,
    peer: str = Query(..., description="Username or chat id"),
    limit: int = Query(15, ge=1, le=100),
):
    try:
        client, profile = await service.pool.get_client(account_id)
        entity = await client.get_entity(peer)
        messages = []
        async for msg in client.iter_messages(entity, limit=limit):
            messages.append({
                "id": msg.id,
                "date": msg.date.isoformat() if msg.date else None,
                "text": msg.message or "",
                "sender_id": msg.sender_id,
            })
        return {"account_id": profile.id, "peer": peer, "messages": messages}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/{account_id}/send")
async def account_send(account_id: str, body: SendMessageRequest):
    try:
        client, profile = await service.pool.get_client(account_id)
        entity = await client.get_entity(body.peer)
        msg = await client.send_message(entity, body.text)
        return {
            "ok": True,
            "account_id": profile.id,
            "message_id": msg.id,
            "date": msg.date.isoformat() if msg.date else None,
        }
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/accounts/{account_id}/reload")
async def account_reload(account_id: str):
    try:
        await service.pool.reload(account_id)
        return {"ok": True, "account_id": account_id, "reloaded": True}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/bots")
async def list_bots():
    return {"bots": service.bots.list_bots()}


@app.post("/bots")
async def register_bot(body: BotRegisterRequest):
    try:
        bot = service.bots.register(body.name, body.token, body.label)
        me = await service.bots.api_call(bot.name, "getMe")
        return {"ok": True, "bot": bot.name, "label": bot.label, "me": me}
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.delete("/bots/{bot_name}")
async def delete_bot(bot_name: str):
    service.bots.remove(bot_name)
    return {"ok": True, "deleted": bot_name}


@app.get("/bots/{bot_name}/me")
async def bot_me(bot_name: str):
    try:
        me = await service.bots.api_call(bot_name, "getMe")
        return {"bot": bot_name, "me": me}
    except KeyError:
        raise HTTPException(404, f"Bot '{bot_name}' not found")
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/bots/{bot_name}/send")
async def bot_send(bot_name: str, body: BotSendRequest):
    try:
        chat_id = int(body.chat_id) if str(body.chat_id).lstrip("-").isdigit() else body.chat_id
        result = await service.bots.api_call(
            bot_name, "sendMessage",
            chat_id=chat_id,
            text=body.text,
            parse_mode=body.parse_mode,
        )
        return {"ok": True, "bot": bot_name, "message": result}
    except KeyError:
        raise HTTPException(404, f"Bot '{bot_name}' not found")
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/bots/{bot_name}/updates")
async def bot_updates(bot_name: str, offset: Optional[int] = None):
    try:
        updates = await service.bots.api_call(bot_name, "getUpdates", offset=offset, timeout=0)
        return {"bot": bot_name, "updates": updates}
    except KeyError:
        raise HTTPException(404, f"Bot '{bot_name}' not found")
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.post("/bots/{bot_name}/api")
async def bot_raw_api(bot_name: str, body: BotApiRequest):
    try:
        result = await service.bots.api_call(bot_name, body.method, **body.params)
        return {"ok": True, "bot": bot_name, "result": result}
    except KeyError:
        raise HTTPException(404, f"Bot '{bot_name}' not found")
    except Exception as exc:
        raise HTTPException(400, str(exc))


@app.get("/commands")
async def list_commands():
    return {
        "account_commands": list(service.commands._account_cmds),
        "bot_commands": list(service.commands._bot_cmds),
        "examples": [
            {"command": "/me", "account_id": "local"},
            {"command": "/dialogs", "account_id": "my_account_id", "args": ["10"]},
            {"command": "/send", "account_id": "local", "args": ["@username", "hello"]},
            {"command": "/me", "bot_name": "mybot"},
            {"command": "/send", "bot_name": "mybot", "args": ["123456789", "hi"]},
        ],
    }


@app.post("/command")
async def run_command(body: CommandRequest):
    if not body.account_id and not body.bot_name:
        body.account_id = get_active_account_id()
    try:
        result = await service.commands.run(
            body.command,
            body.args,
            account_id=body.account_id,
            bot_name=body.bot_name,
        )
        if not result.get("ok", True) and "error" in result:
            raise HTTPException(400, result)
        return result
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(400, str(exc))


if __name__ == "__main__":
    uvicorn.run("api:app", host=API_HOST, port=API_PORT, reload=False)