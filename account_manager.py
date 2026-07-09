"""Discover, import, and switch between multiple Telegram tdata accounts."""

from __future__ import annotations

import json
import shutil
import zipfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import (
    ACCOUNTS_DIR,
    ACTIVE_FILE,
    API_HASH,
    API_ID,
    BASE_DIR,
    IMPORTS_DIR,
    MANIFEST_FILE,
    SESSIONS_DIR,
)
from network_profile import mask_proxy, parse_proxy_url
from opentele.api import UseCurrentSession
from opentele.td import TDesktop
from telethon import TelegramClient


@dataclass
class AccountProfile:
    id: str
    label: str
    tdata_dir: Path
    session_path: Path
    source: str = ""
    proxy: Optional[str] = None
    user_agent: Optional[str] = None

    @property
    def tdata_key(self) -> str:
        return str(self.tdata_dir.resolve())

    @property
    def proxy_masked(self) -> Optional[str]:
        return mask_proxy(self.proxy)

    def apply_proxy_to_client(self, client: TelegramClient) -> None:
        if not self.proxy:
            return
        client.set_proxy(parse_proxy_url(self.proxy).telethon_proxy())


def _default_label(account_id: str, tdata_dir: Path) -> str:
    if account_id == "local":
        return "Local portable"
    if account_id.isdigit():
        return f"+{account_id[:3]}…{account_id[-4:]}"
    return account_id


def _tdata_rank(tdata_dir: Path, account_id: str) -> tuple[int, int]:
    """Prefer flat accounts/{id}/tdata over nested legacy layouts."""
    rel = tdata_dir.relative_to(ACCOUNTS_DIR)
    parts = rel.parts
    if len(parts) == 2 and parts[0] == account_id:
        return (0, len(parts))
    if parts and "account" in parts[0]:
        return (1, len(parts))
    return (2, len(parts))


def discover_accounts() -> list[AccountProfile]:
    """Find every tdata folder under the project."""
    by_id: dict[str, AccountProfile] = {}
    candidates: list[tuple[str, Path]] = []

    root_tdata = BASE_DIR / "tdata"
    if root_tdata.is_dir() and (root_tdata / "key_datas").exists():
        candidates.append(("local", root_tdata))

    if ACCOUNTS_DIR.is_dir():
        for tdata in ACCOUNTS_DIR.rglob("tdata"):
            if not tdata.is_dir() or not (tdata / "key_datas").exists():
                continue
            parent = tdata.parent
            account_id = parent.name if parent.name.isdigit() else tdata.parent.parent.name
            if not account_id.isdigit() and account_id not in ("local",):
                account_id = parent.name
            candidates.append((account_id, tdata))

    manifest = _load_manifest()
    SESSIONS_DIR.mkdir(parents=True, exist_ok=True)

    for account_id, tdata_dir in candidates:
        info = manifest.get(account_id, {})
        profile = AccountProfile(
            id=account_id,
            label=info.get("label", _default_label(account_id, tdata_dir)),
            tdata_dir=tdata_dir,
            session_path=SESSIONS_DIR / f"{account_id}.session",
            source=info.get("source", ""),
            proxy=info.get("proxy") or None,
            user_agent=info.get("user_agent") or None,
        )
        current = by_id.get(account_id)
        if current is None or _tdata_rank(tdata_dir, account_id) < _tdata_rank(
            current.tdata_dir, account_id
        ):
            by_id[account_id] = profile

    return sorted(by_id.values(), key=lambda a: (a.id != "local", a.id))


def _load_manifest() -> dict:
    if MANIFEST_FILE.exists():
        return json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))
    return {}


def save_manifest(accounts: list[AccountProfile]) -> None:
    data = _load_manifest()
    for acct in accounts:
        prev = data.get(acct.id, {})
        entry = {
            "label": acct.label,
            "source": acct.source,
            "tdata_dir": str(acct.tdata_dir.relative_to(BASE_DIR)),
        }
        proxy = acct.proxy if acct.proxy is not None else prev.get("proxy")
        user_agent = acct.user_agent if acct.user_agent is not None else prev.get("user_agent")
        if proxy:
            entry["proxy"] = proxy
        if user_agent:
            entry["user_agent"] = user_agent
        data[acct.id] = entry
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def update_account_network(
    account_id: str,
    *,
    proxy: Optional[str] = None,
    user_agent: Optional[str] = None,
    clear_proxy: bool = False,
    clear_user_agent: bool = False,
) -> AccountProfile:
    try:
        base = resolve_account(account_id)
    except (ValueError, FileNotFoundError):
        base = None

    data = _load_manifest()
    entry = dict(data.get(account_id, {}))
    if not entry and base is not None:
        entry = {
            "label": base.label,
            "source": base.source,
            "tdata_dir": str(base.tdata_dir.relative_to(BASE_DIR)),
        }
    if clear_proxy:
        entry.pop("proxy", None)
    elif proxy is not None:
        entry["proxy"] = proxy.strip() or None
        if entry.get("proxy"):
            parse_proxy_url(entry["proxy"])
    if clear_user_agent:
        entry.pop("user_agent", None)
    elif user_agent is not None:
        entry["user_agent"] = user_agent.strip() or None

    data[account_id] = entry
    MANIFEST_FILE.parent.mkdir(parents=True, exist_ok=True)
    MANIFEST_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return resolve_account(account_id)


def apply_proxy_pool(pool_path: Path) -> dict:
    """Merge a JSON map of {account_id: proxy_url} into the manifest."""
    raw = json.loads(pool_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("proxy pool must be a JSON object")
    updated = []
    for account_id, proxy in raw.items():
        if not proxy:
            continue
        update_account_network(str(account_id), proxy=str(proxy))
        updated.append(str(account_id))
    return {"updated": updated, "count": len(updated)}


def get_active_account_id() -> Optional[str]:
    if ACTIVE_FILE.exists():
        data = json.loads(ACTIVE_FILE.read_text(encoding="utf-8"))
        return data.get("active")
    return None


def set_active_account_id(account_id: str) -> None:
    ACTIVE_FILE.parent.mkdir(parents=True, exist_ok=True)
    ACTIVE_FILE.write_text(
        json.dumps({"active": account_id}, indent=2),
        encoding="utf-8",
    )


def resolve_account(account_id: Optional[str] = None) -> AccountProfile:
    accounts = discover_accounts()
    if not accounts:
        raise FileNotFoundError(
            "No tdata accounts found. Place tdata under ./tdata or accounts/{id}/tdata."
        )

    save_manifest(accounts)

    if account_id:
        for acct in accounts:
            if acct.id == account_id:
                return acct
        ids = ", ".join(a.id for a in accounts)
        raise ValueError(f"Unknown account '{account_id}'. Available: {ids}")

    active = get_active_account_id()
    if active:
        for acct in accounts:
            if acct.id == active:
                return acct

    for acct in accounts:
        if acct.id == "local":
            return acct
    return accounts[0]


async def client_from_profile(profile: AccountProfile) -> TelegramClient:
    tdesk = TDesktop(str(profile.tdata_dir))
    if not tdesk.isLoaded():
        raise RuntimeError(f"tdata not loaded for {profile.id}")
    client = await tdesk.ToTelethon(
        session=str(profile.session_path),
        flag=UseCurrentSession,
        api_id=API_ID,
        api_hash=API_HASH,
    )
    profile.apply_proxy_to_client(client)
    return client


async def probe_profile(profile: AccountProfile) -> dict:
    client = await client_from_profile(profile)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            return {"id": profile.id, "ok": False, "error": "not authorized"}
        me = await client.get_me()
        return {
            "id": profile.id,
            "ok": True,
            "name": me.first_name,
            "username": me.username,
            "phone": me.phone,
            "user_id": me.id,
        }
    finally:
        await client.disconnect()


def _find_existing_tdata(account_id: str) -> Optional[Path]:
    matches: list[Path] = []
    for tdata in ACCOUNTS_DIR.rglob("tdata"):
        if not (tdata / "key_datas").exists():
            continue
        parent = tdata.parent
        found_id = parent.name if parent.name.isdigit() else parent.parent.name
        if found_id == account_id:
            matches.append(tdata)
    if not matches:
        return None
    return sorted(matches, key=lambda d: _tdata_rank(d, account_id))[0]


def import_account_zip(
    zip_path: Path,
    *,
    copy_to_imports: bool = True,
    source: str = "",
) -> str:
    """
    Extract a tdata archive into accounts/{id}/ and return the account id.

    Expected zip layout: {account_id}/tdata/... (account_id is typically a phone number).
    """
    zip_path = Path(zip_path).resolve()
    if not zip_path.is_file():
        raise FileNotFoundError(f"Zip not found: {zip_path}")

    if copy_to_imports:
        IMPORTS_DIR.mkdir(parents=True, exist_ok=True)
        dest = IMPORTS_DIR / zip_path.name
        if dest.resolve() != zip_path:
            shutil.copy2(zip_path, dest)

    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        account_dirs = sorted(
            {
                n.split("/", 1)[0]
                for n in names
                if "/" in n and n.split("/", 1)[0].isdigit()
            }
        )
        if not account_dirs:
            raise ValueError(
                f"No account folder found in {zip_path.name}. "
                "Expected layout: {{account_id}}/tdata/..."
            )
        account_id = account_dirs[0]
        if _find_existing_tdata(account_id) is not None:
            return account_id
        ACCOUNTS_DIR.mkdir(parents=True, exist_ok=True)
        zf.extractall(ACCOUNTS_DIR)

    if source:
        data = _load_manifest()
        entry = data.get(account_id, {})
        entry["source"] = source
        data[account_id] = entry
        MANIFEST_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")

    return account_id


def import_accounts_from_directory(
    directory: Path,
    *,
    source: str = "",
) -> dict:
    """Import every .zip in a directory."""
    directory = Path(directory).resolve()
    if not directory.is_dir():
        raise NotADirectoryError(f"Not a directory: {directory}")

    imported: list[str] = []
    skipped: list[str] = []
    errors: list[dict] = []

    for zpath in sorted(directory.glob("*.zip")):
        try:
            account_id = import_account_zip(zpath, source=source or str(directory))
            if account_id in imported:
                skipped.append(zpath.name)
            else:
                imported.append(account_id)
        except Exception as exc:
            errors.append({"file": zpath.name, "error": str(exc)})

    accounts = discover_accounts()
    save_manifest(accounts)
    return {
        "imported": imported,
        "skipped": skipped,
        "errors": errors,
        "accounts": [
            {
                "id": acct.id,
                "label": acct.label,
                "tdata_dir": str(acct.tdata_dir.relative_to(BASE_DIR)),
            }
            for acct in accounts
        ],
    }