#!/usr/bin/env python3
"""
Interactive Telegram client with multi-account support.
Loads sessions from portable tdata folders via opentele-ng.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from account_manager import (
    AccountProfile,
    client_from_profile,
    discover_accounts,
    get_active_account_id,
    import_accounts_from_directory,
    resolve_account,
    set_active_account_id,
)
from config import API_HASH, API_ID, BASE_DIR, TELEGRAM_DESKTOP_EXE
from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table
from telethon import TelegramClient, errors
from telethon.tl.types import Channel, Chat, User

console = Console()


@dataclass
class DeepLink:
    action: str
    domain: Optional[str] = None
    phone: Optional[str] = None
    post: Optional[str] = None
    start: Optional[str] = None
    invite: Optional[str] = None
    raw: str = ""


def parse_deep_link(url: str) -> Optional[DeepLink]:
    url = url.strip()
    if url.startswith("tg://"):
        parsed = urlparse(url)
        action = parsed.netloc or parsed.path.lstrip("/")
        params = {k: v[0] for k, v in parse_qs(parsed.query).items()}
        return DeepLink(
            action=action,
            domain=params.get("domain"),
            phone=params.get("phone"),
            post=params.get("post"),
            start=params.get("start"),
            invite=params.get("invite"),
            raw=url,
        )
    if url.startswith("@"):
        return DeepLink(action="resolve", domain=url[1:], raw=url)
    if re.fullmatch(r"[A-Za-z0-9_]{4,32}", url):
        return DeepLink(action="resolve", domain=url, raw=url)
    return None


def peer_label(entity) -> str:
    if isinstance(entity, User):
        name = f"{entity.first_name or ''} {entity.last_name or ''}".strip()
        return name or entity.username or f"user:{entity.id}"
    if isinstance(entity, (Channel, Chat)):
        return entity.title or f"chat:{entity.id}"
    return str(entity)


class InteractiveTelegram:
    def __init__(self, client: TelegramClient, profile: AccountProfile) -> None:
        self.client = client
        self.profile = profile
        self._connected = False

    @classmethod
    async def create(
        cls,
        account_id: Optional[str] = None,
        force_phone: bool = False,
    ) -> InteractiveTelegram:
        profile = resolve_account(account_id)
        set_active_account_id(profile.id)

        if force_phone:
            client = TelegramClient(str(profile.session_path), API_ID, API_HASH)
            return cls(client, profile)

        console.print(f"[cyan]Loading tdata for[/] {profile.label} ({profile.id})…")
        try:
            client = await client_from_profile(profile)
            return cls(client, profile)
        except Exception as exc:
            console.print(f"[red]tdata failed ({exc}).[/] Falling back to phone login.")
            client = TelegramClient(str(profile.session_path), API_ID, API_HASH)
            return cls(client, profile)

    async def connect(self) -> None:
        await self.client.connect()
        self._connected = True

    async def ensure_authorized(self) -> None:
        if await self.client.is_user_authorized():
            me = await self.client.get_me()
            console.print(
                f"[green]Logged in as[/] {me.first_name} "
                f"(@{me.username or 'no-username'}) "
                f"[dim][{self.profile.label}][/]"
            )
            return

        console.print(Panel(
            f"Could not load tdata for [cyan]{self.profile.label}[/].\n"
            "Close Telegram Desktop if it's running, then retry.\n"
            "Or log in manually below.",
            title="Login required",
        ))

        phone = Prompt.ask("Phone number (international format, e.g. +15551234567)")
        await self.client.send_code_request(phone)
        code = Prompt.ask("Code from Telegram")

        try:
            await self.client.sign_in(phone, code)
        except errors.SessionPasswordNeededError:
            twofa = self.profile.tdata_dir / "2fa.txt"
            hint = " (check tdata/2fa.txt)" if twofa.exists() else ""
            password = getpass.getpass(f"Two-factor password{hint}: ")
            await self.client.sign_in(password=password)

        me = await self.client.get_me()
        console.print(f"[green]Success![/] Logged in as {me.first_name}")

    async def switch_account(self, account_id: Optional[str] = None) -> Optional[InteractiveTelegram]:
        await self.client.disconnect()
        self._connected = False

        if account_id is None:
            accounts = discover_accounts()
            table = Table(title="Switch account")
            table.add_column("#", style="dim")
            table.add_column("ID")
            table.add_column("Label")
            table.add_column("Active", justify="center")
            for i, acct in enumerate(accounts, 1):
                mark = "●" if acct.id == self.profile.id else ""
                table.add_row(str(i), acct.id, acct.label, mark)
            console.print(table)
            pick = Prompt.ask("Account # or id")
            if pick.isdigit() and 1 <= int(pick) <= len(accounts):
                account_id = accounts[int(pick) - 1].id
            else:
                account_id = pick

        new_app = await InteractiveTelegram.create(account_id=account_id)
        await new_app.connect()
        await new_app.ensure_authorized()
        return new_app

    async def resolve_peer(self, link: DeepLink):
        if link.action == "resolve" and link.domain:
            return await self.client.get_entity(link.domain)
        if link.action == "join" and link.invite:
            return await self.client.get_entity(link.invite)
        console.print(f"[yellow]Unsupported link:[/] {link.raw}")
        return None

    async def handle_deep_link(self, link: DeepLink) -> None:
        console.print(f"[cyan]Link:[/] {link.raw}")
        entity = await self.resolve_peer(link)
        if not entity:
            return
        label = peer_label(entity)
        console.print(Panel(f"[bold]{label}[/]\nID: {entity.id}", title="Opened"))
        if link.post:
            msg = await self.client.get_messages(entity, ids=int(link.post))
            if msg:
                self._print_message(msg)
            return
        await self.show_messages(entity)

    def _print_message(self, msg) -> None:
        ts = msg.date.strftime("%Y-%m-%d %H:%M") if msg.date else "?"
        sender = getattr(msg.sender, "first_name", None) or "?"
        text = (msg.message or "[media/no text]")[:500]
        console.print(f"[dim]{ts}[/] [bold]{sender}:[/] {text}")

    async def show_messages(self, entity, limit: int = 15) -> None:
        label = peer_label(entity)
        console.print(f"\n[bold]Recent messages in {label}[/]\n")
        async for msg in self.client.iter_messages(entity, limit=limit):
            self._print_message(msg)

    async def list_dialogs(self, limit: int = 20) -> list:
        dialogs = []
        table = Table(title=f"Dialogs — {self.profile.label}")
        table.add_column("#", style="dim")
        table.add_column("Name")
        table.add_column("Type")
        table.add_column("Unread", justify="right")
        i = 0
        async for dialog in self.client.iter_dialogs(limit=limit):
            i += 1
            dialogs.append(dialog)
            table.add_row(str(i), dialog.name, type(dialog.entity).__name__, str(dialog.unread_count))
        console.print(table)
        return dialogs

    async def send_message(self, entity, text: str) -> None:
        await self.client.send_message(entity, text)
        console.print("[green]Message sent.[/]")

    async def list_accounts(self) -> None:
        accounts = discover_accounts()
        table = Table(title="Available accounts")
        table.add_column("ID")
        table.add_column("Label")
        table.add_column("tdata")
        table.add_column("Active", justify="center")
        for acct in accounts:
            mark = "●" if acct.id == self.profile.id else ""
            table.add_row(acct.id, acct.label, str(acct.tdata_dir.relative_to(BASE_DIR)), mark)
        console.print(table)

    async def run_menu(self, initial_link: Optional[DeepLink] = None) -> None:
        await self.connect()
        await self.ensure_authorized()

        if initial_link:
            await self.handle_deep_link(initial_link)

        app: InteractiveTelegram = self
        while True:
            console.print()
            console.print(f"[bold]── Interactive Telegram ──[/] [dim]({app.profile.label})[/]")
            console.print("  [1] List dialogs")
            console.print("  [2] Open chat by username")
            console.print("  [3] Read messages")
            console.print("  [4] Send message")
            console.print("  [5] Open link (tg:// or @username)")
            console.print("  [6] Account info")
            console.print("  [7] Launch Telegram Desktop")
            console.print("  [8] Reload current account from tdata")
            console.print("  [9] Switch account")
            console.print("  [0] List all accounts")
            console.print("  [q] Quit")

            choice = Prompt.ask("Choice", default="1").strip().lower()

            if choice in ("q", "quit", "exit"):
                break
            elif choice == "1":
                await app.list_dialogs()
            elif choice == "2":
                username = Prompt.ask("Username (with or without @)")
                link = parse_deep_link(username)
                if link:
                    await app.handle_deep_link(link)
            elif choice == "3":
                target = Prompt.ask("Username or dialog # from list")
                entity = await app._resolve_target(target)
                if entity:
                    limit = int(Prompt.ask("How many messages", default="15"))
                    await app.show_messages(entity, limit=limit)
            elif choice == "4":
                target = Prompt.ask("Username or dialog #")
                entity = await app._resolve_target(target)
                if entity:
                    text = Prompt.ask("Message text")
                    await app.send_message(entity, text)
            elif choice == "5":
                url = Prompt.ask("tg:// URL or @username")
                link = parse_deep_link(url)
                if link:
                    await app.handle_deep_link(link)
            elif choice == "6":
                me = await app.client.get_me()
                console.print(Panel(
                    f"Account slot: {app.profile.id}\n"
                    f"Label: {app.profile.label}\n"
                    f"Name: {me.first_name} {me.last_name or ''}\n"
                    f"Username: @{me.username or 'none'}\n"
                    f"Phone: {me.phone or 'hidden'}\n"
                    f"ID: {me.id}",
                    title="Account",
                ))
            elif choice == "7":
                app._launch_desktop_exe()
            elif choice == "8":
                await app.client.disconnect()
                app = await InteractiveTelegram.create(account_id=app.profile.id)
                await app.connect()
                await app.ensure_authorized()
            elif choice == "9":
                switched = await app.switch_account()
                if switched:
                    app = switched
            elif choice == "0":
                await app.list_accounts()
            else:
                console.print("[yellow]Unknown option[/]")

        await app.client.disconnect()

    async def _resolve_target(self, target: str):
        target = target.strip()
        if target.isdigit():
            dialogs = []
            async for d in self.client.iter_dialogs(limit=50):
                dialogs.append(d)
            idx = int(target) - 1
            if 0 <= idx < len(dialogs):
                return dialogs[idx].entity
            console.print("[red]Invalid dialog number[/]")
            return None
        link = parse_deep_link(target)
        if link:
            return await self.resolve_peer(link)
        return None

    def _launch_desktop_exe(self) -> None:
        candidates = []
        if TELEGRAM_DESKTOP_EXE:
            candidates.append(Path(TELEGRAM_DESKTOP_EXE))
        candidates.extend([
            BASE_DIR / "Telegram.exe",
            BASE_DIR / "Telegram Desktop.exe",
        ])
        exe = next((p for p in candidates if p.exists()), None)
        if not exe:
            console.print(
                "[red]Telegram Desktop not found.[/] "
                "Set TELEGRAM_DESKTOP_EXE or place Telegram.exe in the project root."
            )
            return
        console.print(f"[cyan]Launching[/] {exe} …")
        subprocess.Popen([str(exe)], cwd=str(exe.parent), shell=False)


def extract_deep_link_from_argv(argv: list[str]) -> Optional[DeepLink]:
    if "--" in argv:
        pos = argv.index("--")
        rest = argv[pos + 1 :]
        if rest:
            return parse_deep_link(" ".join(rest))
    for arg in argv:
        if arg.startswith("tg://"):
            return parse_deep_link(arg)
    return None


async def main() -> None:
    parser = argparse.ArgumentParser(
        description="Interactive Telegram client with multi-account tdata support",
    )
    parser.add_argument("target", nargs="?", help="Optional @username or tg:// link")
    parser.add_argument("--account", "-a", help="Account id to use (e.g. local)")
    parser.add_argument("--list-accounts", action="store_true", help="List accounts and exit")
    parser.add_argument(
        "--import-directory",
        type=Path,
        metavar="DIR",
        help="Import all .zip archives from a directory and exit",
    )
    parser.add_argument(
        "--phone-login",
        action="store_true",
        help="Skip tdata and log in with phone number instead",
    )
    args = parser.parse_args()

    if args.import_directory:
        console.print(f"[cyan]Importing zips from[/] {args.import_directory} …")
        result = import_accounts_from_directory(args.import_directory)
        console.print(f"[green]Done.[/] imported={len(result['imported'])}, total={len(result['accounts'])}")
        for acct in result["accounts"]:
            console.print(f"  [cyan]{acct['id']}[/] → {acct['tdata_dir']}")
        return

    if args.list_accounts:
        accounts = discover_accounts()
        table = Table(title="Accounts")
        table.add_column("ID")
        table.add_column("Label")
        table.add_column("tdata")
        for acct in accounts:
            table.add_row(acct.id, acct.label, str(acct.tdata_dir.relative_to(BASE_DIR)))
        console.print(table)
        return

    initial_link = parse_deep_link(args.target) if args.target else None
    if not initial_link:
        initial_link = extract_deep_link_from_argv(sys.argv)

    accounts = discover_accounts()
    acct_summary = ", ".join(f"{a.id}" for a in accounts) or "(none — add tdata first)"
    console.print(Panel(
        "[bold]Interactive Telegram[/] — multi-account\n\n"
        f"Available: [cyan]{acct_summary}[/]\n"
        "Switch in-menu with [cyan]9[/] or launch with [cyan]--account ID[/]\n"
        "Close Telegram Desktop if tdata reload fails.",
        title="telegram-tdata-api",
    ))

    app = await InteractiveTelegram.create(
        account_id=args.account,
        force_phone=args.phone_login,
    )
    try:
        await app.run_menu(initial_link=initial_link)
    except KeyboardInterrupt:
        console.print("\n[yellow]Interrupted[/]")
    finally:
        if app._connected:
            await app.client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())