#!/usr/bin/env python3
"""CLI helper to import tdata zip archives into accounts/."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from account_manager import discover_accounts, import_account_zip, import_accounts_from_directory
from config import BASE_DIR


def main() -> int:
    parser = argparse.ArgumentParser(description="Import tdata .zip archives")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--zip", type=Path, help="Path to a single .zip archive")
    group.add_argument("--directory", type=Path, help="Import all .zip files in a directory")
    parser.add_argument("--source", default="", help="Optional manifest source label")
    args = parser.parse_args()

    try:
        if args.zip:
            account_id = import_account_zip(args.zip, source=args.source)
            print(f"Imported account: {account_id}")
        else:
            result = import_accounts_from_directory(args.directory, source=args.source)
            print(f"Imported: {', '.join(result['imported']) or '(none)'}")
            if result["errors"]:
                print("Errors:", file=sys.stderr)
                for err in result["errors"]:
                    print(f"  {err['file']}: {err['error']}", file=sys.stderr)

        accounts = discover_accounts()
        print(f"\nRegistered accounts ({len(accounts)}):")
        for acct in accounts:
            rel = acct.tdata_dir.relative_to(BASE_DIR)
            print(f"  {acct.id:>16}  {rel}")
        return 0
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())