"""Compare two *existing* benchmark packages; never issue an inference request."""

import json
from datetime import UTC, datetime
from pathlib import Path

from backend.core.word import accept_all


def load(root, name):
    return json.loads((root / f"{name}.json").read_text())


def observations(root):
    report = load(root, "Deal_Integrity_Report")
    summary = load(root, "Run_Summary")
    source = next(d for d in report["documents"] if "Term Sheet" in d["filename"])
    scan = source["pages"][1]
    return {
        "mode": summary["mode"],
        "model": summary["model"],
        "page_2": scan,
        "documents": sorted(d["sha256"] for d in report["documents"]),
        "facts": {f["fact_key"]: f["normalized_value"] for f in report["facts"]},
        "accepted": accept_all((root / "Helioform_SPA_Redlined.docx").read_bytes()),
        "sensitivity": report["sensitivity"],
    }


def main():
    rows = []

    def check(name, ok, detail=""):
        status = "PASS" if ok else "FAIL"
        print(status, name)
        rows.append(dict(name=name, status=status, detail=detail))

    try:
        a = observations(Path("outputs"))
        b = observations(Path("outputs/live"))
        pages = [x["page_2"] for x in (a, b)]
        check(
            "Same 38 original files",
            len(a["documents"]) == 38 and a["documents"] == b["documents"],
        )
        check("Same page raster", pages[0]["image_sha256"] == pages[1]["image_sha256"])
        check(
            "Separate replay and live OCR",
            pages[0]["backend"] == "replay"
            and pages[1]["backend"] in ("vllm", "mlx", "transformers"),
            [
                {k: p[k] for k in ("backend", "image_sha256", "doclang_sha256")}
                for p in pages
            ],
        )
        check(
            "Live model review",
            b["mode"] == "live" and b["model"] != a["model"],
            b["model"],
        )
        for key, expected in {
            "major_investor_threshold": "2000000",
            "no_shop": "45 days",
            "board_size": "4",
            "employee_frequency": "monthly",
        }.items():
            values = [x["facts"].get(key) for x in (a, b)]
            check(key, values == [expected, expected], values)
        for key in ["fees", "observer", "founder_vesting"]:
            values = [
                str(x["facts"].get(key, "")).replace("’", "'").casefold()
                for x in (a, b)
            ]
            check(key, bool(values[0]) and values[0] == values[1], values)
        check(
            "Both pricing sensitivities",
            len(a["sensitivity"]) == 2 and a["sensitivity"] == b["sensitivity"],
        )
        check("Accepted draft text", a["accepted"] == b["accepted"])
    except (FileNotFoundError, KeyError, IndexError, StopIteration) as exc:
        rows.append(dict(name="Complete packages", status="BLOCKED", detail=str(exc)))
    report = dict(
        generated_at=datetime.now(UTC).isoformat(),
        scope="Artifact comparison only",
        checks=rows,
    )
    Path("evals/benchmark_comparison.json").write_text(
        json.dumps(report, indent=2) + "\n"
    )
    return int(any(row["status"] != "PASS" for row in rows))


if __name__ == "__main__":
    raise SystemExit(main())
