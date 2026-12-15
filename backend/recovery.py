"""Private operator entrypoint. Failure is a page, never clearance to reopen."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from backend import backup, ops, vault


def images():
    return os.environ["LEDGER_IMAGES"].split(",")


async def run(args):
    if args.action == "verify":
        return backup.monitor(args.path)
    async with ops.connect() as db:
        if args.action == "control":
            return await vault.export(db, args.path)
        folder = await backup.capture(db, ops.blob_store(), args.path, images(), args.days)
        return {"set": folder.name}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("control", "verify", "backup"):
        cmd = sub.add_parser(name)
        cmd.add_argument("path", type=Path)
    cmd.add_argument("--days", type=int, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run(args)), default=str))
    except Exception as exc:
        print(f"ALERT {args.action}: {type(exc).__name__}; keep fenced", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
