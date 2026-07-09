"""Shared Telegram service: user accounts (Telethon) + bots (Bot API)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import httpx
from account_manager import (
    AccountProfile,
    client_from_profile,
    discover_accounts,
    get_active_account_id,
    resolve_account,
    set_active_account_id,
)
from config import BOTS_FILE
from telethon import TelegramClient
from telethon.tl.types import Channel, Chat, User


def _serialize_user(entity) -> dict:
    if isinstance(entity, User):
        return {
            "type": "user",
            "id": entity.id,
            "name": f"{entity.first_name or ''} {entity.last_name or ''}".strip(),
            "username": entity.username,
        }
    if isinstance(entity, (Channel, Chat)):
        return {
            "type": type(entity).__name__.lower(),
            "id": entity.id,
            "title": getattr(entity, "title", None),
            "username": getattr(entity, "username", None),
        }
    return {"type": "unknown", "id": getattr(entity, "id", None)}


def _serialize_message(msg) -> dict:
    return {
        "id": msg.id,
        "date": msg.date.isoformat() if msg.date else None,
        "text": msg.message or "",
        "sender_id": msg.sender_id,
        "out": msg.out,
    }


@dataclass
class BotProfile:
    name: str
    token: str
    label: str = ""


class BotManager:
    def __init__(self) -> None:
        self._bots: dict[str, BotProfile] = {}
        self._load()

    def _load(self) -> None:
        if not BOTS_FILE.exists():
            BOTS_FILE.parent.mkdir(parents=True, exist_ok=True)
            BOTS_FILE.write_text(json.dumps({"bots": {}}, indent=2), encoding="utf-8")
        data = json.loads(BOTS_FILE.read_text(encoding="utf-8"))
        self._bots = {
            name: BotProfile(name=name, token=info["token"], label=info.get("label", name))
            for name, info in data.get("bots", {}).items()
        }

    def _save(self) -> None:
        data = {
            "bots": {
                name: {"token": bot.token, "label": bot.label}
                for name, bot in self._bots.items()
            }
        }
        BOTS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")

    def list_bots(self) -> list[dict]:
        return [
            {"name": b.name, "label": b.label, "token_set": bool(b.token)}
            for b in self._bots.values()
        ]

    def get(self, name: str) -> BotProfile:
        if name not in self._bots:
            raise KeyError(f"Unknown bot '{name}'")
        return self._bots[name]

    def register(self, name: str, token: str, label: str = "") -> BotProfile:
        bot = BotProfile(name=name, token=token, label=label or name)
        self._bots[name] = bot
        self._save()
        return bot

    def remove(self, name: str) -> None:
        self._bots.pop(name, None)
        self._save()

    async def api_call(self, name: str, method: str, **params) -> dict:
        bot = self.get(name)
        url = f"https://api.telegram.org/bot{bot.token}/{method}"
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.post(url, json={k: v for k, v in params.items() if v is not None})
            data = resp.json()
            if not data.get("ok"):
                raise RuntimeError(data.get("description", "Bot API error"))
            return data.get("result", data)


class AccountPool:
    """Keep Telethon clients connected per account."""

    def __init__(self) -> None:
        self._clients: dict[str, TelegramClient] = {}
        self._profiles: dict[str, AccountProfile] = {}

    async def get_client(self, account_id: Optional[str] = None) -> tuple[TelegramClient, AccountProfile]:
        profile = resolve_account(account_id)
        if profile.id not in self._clients:
            client = await client_from_profile(profile)
            await client.connect()
            if not await client.is_user_authorized():
                await client.disconnect()
                raise RuntimeError(f"Account '{profile.id}' not authorized")
            self._clients[profile.id] = client
            self._profiles[profile.id] = profile
        return self._clients[profile.id], self._profiles[profile.id]

    async def disconnect_all(self) -> None:
        for client in self._clients.values():
            try:
                await client.disconnect()
            except Exception:
                pass
        self._clients.clear()
        self._profiles.clear()

    async def reload(self, account_id: str) -> tuple[TelegramClient, AccountProfile]:
        if account_id in self._clients:
            await self._clients[account_id].disconnect()
            del self._clients[account_id]
            self._profiles.pop(account_id, None)
        return await self.get_client(account_id)


class CommandRegistry:
    """Slash-style commands for accounts and bots."""

    def __init__(self, pool: AccountPool, bots: BotManager) -> None:
        self.pool = pool
        self.bots = bots
        self._account_cmds: dict[str, Callable] = {
            "help": self._cmd_help,
            "me": self._cmd_me,
            "dialogs": self._cmd_dialogs,
            "messages": self._cmd_messages,
            "send": self._cmd_send,
            "resolve": self._cmd_resolve,
            "switch": self._cmd_switch,
            "accounts": self._cmd_accounts,
            "clear": self._cmd_clear,
        }
        self._bot_cmds: dict[str, Callable] = {
            "help": self._bot_help,
            "me": self._bot_me,
            "send": self._bot_send,
            "updates": self._bot_updates,
            "setcommands": self._bot_setcommands,
            "delete": self._bot_delete,
        }

    async def run(
        self,
        command: str,
        args: list[str],
        *,
        account_id: Optional[str] = None,
        bot_name: Optional[str] = None,
    ) -> dict:
        command = command.lstrip("/").lower()
        if bot_name:
            handler = self._bot_cmds.get(command)
            if not handler:
                return {"ok": False, "error": f"Unknown bot command '/{command}'", "available": list(self._bot_cmds)}
            return await handler(bot_name, args)
        handler = self._account_cmds.get(command)
        if not handler:
            return {"ok": False, "error": f"Unknown command '/{command}'", "available": list(self._account_cmds)}
        return await handler(account_id, args)

    async def _cmd_help(self, account_id: Optional[str], args: list[str]) -> dict:
        return {
            "ok": True,
            "account_commands": list(self._account_cmds),
            "bot_commands": list(self._bot_cmds),
            "usage": "POST /command {command, args, account_id} or {command, args, bot_name}",
        }

    async def _cmd_me(self, account_id: Optional[str], args: list[str]) -> dict:
        client, profile = await self.pool.get_client(account_id)
        me = await client.get_me()
        return {
            "ok": True,
            "account_id": profile.id,
            "label": profile.label,
            "user_id": me.id,
            "name": me.first_name,
            "username": me.username,
            "phone": me.phone,
        }

    async def _cmd_dialogs(self, account_id: Optional[str], args: list[str]) -> dict:
        limit = int(args[0]) if args else 20
        client, profile = await self.pool.get_client(account_id)
        dialogs = []
        async for d in client.iter_dialogs(limit=limit):
            dialogs.append({
                "id": d.id,
                "name": d.name,
                "unread": d.unread_count,
                "peer": _serialize_user(d.entity),
            })
        return {"ok": True, "account_id": profile.id, "dialogs": dialogs}

    async def _cmd_messages(self, account_id: Optional[str], args: list[str]) -> dict:
        if not args:
            return {"ok": False, "error": "Usage: /messages <peer> [limit]"}
        peer, *rest = args
        limit = int(rest[0]) if rest else 15
        client, profile = await self.pool.get_client(account_id)
        entity = await client.get_entity(peer)
        messages = []
        async for msg in client.iter_messages(entity, limit=limit):
            messages.append(_serialize_message(msg))
        return {"ok": True, "account_id": profile.id, "peer": _serialize_user(entity), "messages": messages}

    async def _cmd_send(self, account_id: Optional[str], args: list[str]) -> dict:
        if len(args) < 2:
            return {"ok": False, "error": "Usage: /send <peer> <text>"}
        peer, text = args[0], " ".join(args[1:])
        client, profile = await self.pool.get_client(account_id)
        entity = await client.get_entity(peer)
        msg = await client.send_message(entity, text)
        return {"ok": True, "account_id": profile.id, "message": _serialize_message(msg)}

    async def _cmd_resolve(self, account_id: Optional[str], args: list[str]) -> dict:
        if not args:
            return {"ok": False, "error": "Usage: /resolve <username>"}
        client, profile = await self.pool.get_client(account_id)
        entity = await client.get_entity(args[0])
        return {"ok": True, "account_id": profile.id, "peer": _serialize_user(entity)}

    async def _cmd_switch(self, account_id: Optional[str], args: list[str]) -> dict:
        if not args:
            return {"ok": False, "error": "Usage: /switch <account_id>"}
        new_id = args[0]
        set_active_account_id(new_id)
        client, profile = await self.pool.get_client(new_id)
        me = await client.get_me()
        return {"ok": True, "active": profile.id, "name": me.first_name}

    async def _cmd_accounts(self, account_id: Optional[str], args: list[str]) -> dict:
        active = get_active_account_id()
        return {
            "ok": True,
            "active": active,
            "accounts": [
                {"id": a.id, "label": a.label, "active": a.id == active}
                for a in discover_accounts()
            ],
        }

    async def _cmd_clear(self, account_id: Optional[str], args: list[str]) -> dict:
        client, profile = await self.pool.get_client(account_id)
        deleted, failed = 0, 0
        errors = []
        async for dialog in client.iter_dialogs():
            try:
                await client.delete_dialog(dialog, revoke=True)
                deleted += 1
            except Exception as exc:
                failed += 1
                errors.append({"name": dialog.name, "error": str(exc)})
        return {"ok": True, "account_id": profile.id, "deleted": deleted, "failed": failed, "errors": errors}

    async def _bot_help(self, bot_name: str, args: list[str]) -> dict:
        return {"ok": True, "commands": list(self._bot_cmds), "bot": bot_name}

    async def _bot_me(self, bot_name: str, args: list[str]) -> dict:
        result = await self.bots.api_call(bot_name, "getMe")
        return {"ok": True, "bot": bot_name, "me": result}

    async def _bot_send(self, bot_name: str, args: list[str]) -> dict:
        if len(args) < 2:
            return {"ok": False, "error": "Usage: /send <chat_id> <text>"}
        chat_id, text = args[0], " ".join(args[1:])
        try:
            chat_id = int(chat_id)
        except ValueError:
            pass
        result = await self.bots.api_call(bot_name, "sendMessage", chat_id=chat_id, text=text)
        return {"ok": True, "bot": bot_name, "message": result}

    async def _bot_updates(self, bot_name: str, args: list[str]) -> dict:
        offset = int(args[0]) if args else None
        result = await self.bots.api_call(bot_name, "getUpdates", offset=offset, timeout=0)
        return {"ok": True, "bot": bot_name, "updates": result}

    async def _bot_setcommands(self, bot_name: str, args: list[str]) -> dict:
        commands = [
            {"command": "start", "description": "Start the bot"},
            {"command": "help", "description": "Show help"},
            {"command": "status", "description": "Bot status"},
        ]
        result = await self.bots.api_call(bot_name, "setMyCommands", commands=commands)
        return {"ok": True, "bot": bot_name, "result": result}

    async def _bot_delete(self, bot_name: str, args: list[str]) -> dict:
        self.bots.remove(bot_name)
        return {"ok": True, "deleted": bot_name}


class TelegramService:
    def __init__(self) -> None:
        self.pool = AccountPool()
        self.bots = BotManager()
        self.commands = CommandRegistry(self.pool, self.bots)

    async def shutdown(self) -> None:
        await self.pool.disconnect_all()


service = TelegramService()