"""Private operator entrypoint. Failure is a page, never clearance to reopen."""
import argparse
import asyncio
import json
import os
import sys
from pathlib import Path

from backend import backup, ops, restore, retention, vault


def images():
    return os.environ["LEDGER_IMAGES"].split(",")


async def run(args):
    match args.action:
        case "verify":
            return backup.monitor(args.path)
        case "restore":
            return await restore.restore(args.path, args.control, images(), ops.blob_store())
    async with ops.connect() as db:
        if args.action == "clearance":
            return await restore.clearance(db)
        if args.action == "retain":
            return await retention.batch(db, args.org, args.days, args.limit, args.apply)
        if args.action == "control":
            return await vault.export(db, args.path)
        folder = await backup.capture(db, ops.blob_store(), args.path, images(), args.days)
        return {"set": folder.name}


def main():
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("control", "verify"):
        sub.add_parser(name).add_argument("path", type=Path)
    cmd = sub.add_parser("backup")
    cmd.add_argument("path", type=Path)
    cmd.add_argument("--days", type=int, required=True)
    sub.add_parser("clearance")
    target = sub.add_parser("restore")
    target.add_argument("path", type=Path)
    target.add_argument("control", type=Path)
    target.add_argument("--fenced", action="store_true", required=True)
    batch = sub.add_parser("retain")
    batch.add_argument("org")
    batch.add_argument("--days", type=int, required=True)
    batch.add_argument("--limit", type=int, default=10)
    batch.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        print(json.dumps(asyncio.run(run(args)), default=str))
    except Exception as exc:
        print(f"ALERT {args.action}: {type(exc).__name__}; keep fenced", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
