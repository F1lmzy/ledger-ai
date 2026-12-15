"""Run fresh drafting decisions offline. Use only in a private local environment."""

import argparse
import json
from importlib import import_module
from pathlib import Path
from tempfile import TemporaryDirectory

from . import Prerequisite

PUBLIC = ("juniper", "quarry")
CODES = {"PASS": 0, "QUALITY_FAIL": 1, "BLOCKED": 2, "ERROR": 3}


def run(name, folder):
    module = import_module(f".{name}", __package__)
    from .adapter import evaluate

    if name == "helioform":
        folder = module.private_room()
    case = module.prepare(folder)
    return evaluate(case, folder)


def attempt(name):
    try:
        with TemporaryDirectory() as tmp:
            return run(name, Path(tmp))
    except ModuleNotFoundError as exc:
        return dict(name=name, status="BLOCKED", reason=f"Missing dependency: {exc.name}")
    except Prerequisite as exc:
        return dict(name=name, status="BLOCKED", reason=str(exc))
    except Exception as exc:
        return dict(name=name, status="ERROR", reason=f"{type(exc).__name__}: {exc}"[:240])


def display(metric):
    if not metric["denominator"]:
        return "N/A"
    return f"{metric['numerator']}/{metric['denominator']}"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--helioform", action="store_true", help="Also run the private local room")
    args = parser.parse_args(argv)
    names = [*PUBLIC, "helioform"] if args.helioform else PUBLIC
    args.out.mkdir(parents=True, exist_ok=True)
    rows = []
    for name in names:
        row = attempt(name)
        rows.append(row)
        detail = row.get("reason")
        if not detail:
            detail = (f"material {display(row['material_recall'])} "
                      f"instances {display(row['instance_coverage'])} "
                      f"unscored {sum(row['unscored'].values())} "
                      f"unexpected {len(row['unexpected_changes'])}")
        print(name, row["status"], detail, flush=True)

    report = dict(version=1, mode="offline-replay", cases=rows)
    (args.out / "drafting.json").write_text(json.dumps(report, indent=2) + "\n")
    return max(CODES[row["status"]] for row in rows)


if __name__ == "__main__":
    raise SystemExit(main())
