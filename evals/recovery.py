"""Isolated Compose acceptance run. Never interrupt the developer's primary stack."""

import json
import os
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path

import httpx

from backend.core.word.oracle import accept_all, project, reject_all, revisions
from backend.core.word.package import COMMENTS, DOC, W, parse, unpack
from evals.benchmark import ROOM, register

ROOT = Path(os.getenv("RECOVERY_DIR","outputs/reliability"))
URL = "http://127.0.0.1:" + os.getenv("API_PORT","18000")


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def upload(name, resume=None):
    start = time.monotonic()
    files = sorted(p for p in ROOM.rglob("*") if p.suffix in {".pdf", ".docx", ".xlsx"})
    assert len(files) == 38
    with httpx.Client(base_url=URL, timeout=600) as client:
        if resume:
            mid = resume
        else:
            response = client.post("/api/matters", json={"name": "Recovery · " + name})
            mid = response.raise_for_status().json()["matter"]["id"]
        base = "/api/matters/" + mid
        inventory = (
            client.get(base + "/inventory").raise_for_status().json()["documents"]
        )
        existing = {d["filename"]: d for d in inventory}
        for n, path in enumerate(files, 1):
            print(name, n, flush=True)
            doc = existing.get(path.name) or register(client, base, path)
            if doc["role"] == "target_docx":
                target = doc["id"]
        result = dict(
            mid=mid,
            did=target,
            ingestion=time.monotonic() - start,
            resumed_after=len(existing),
        )
        save(ROOT / name / "inputs.json", result)
        return result


def ingest():
    with ThreadPoolExecutor(2) as pool:
        return list(pool.map(upload, ["reference", "recovered"]))


def compose(*args, check=True):
    env = dict(
        os.environ,
        PG_PORT=os.getenv("PG_PORT","15432"),
        API_PORT=os.getenv("API_PORT","18000"),
        TEMPORAL_PORT=os.getenv("TEMPORAL_PORT","17233"),
        TEMPORAL_UI_PORT=os.getenv("TEMPORAL_UI_PORT","18233"),
        OFFICE_PORT=os.getenv("OFFICE_PORT","18082"),
        RECOVERY_TEST="1",
    )
    command = ["docker", "compose"]
    for path in (".env", ".env.recovery.local"):
        if Path(path).is_file():
            command.extend(["--env-file", path])
    return subprocess.run(
        [*command, "-p", os.getenv("RECOVERY_PROJECT","ledger-recovery"), *args],
        env=env,
        check=check,
        capture_output=True,
        text=True,
    )


def wait(condition, timeout=240):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            result = condition()
            if result:
                return result
        except httpx.TransportError:
            pass
        time.sleep(0.5)
    raise TimeoutError(str(condition))


def interrupt(stage):
    def paused():
        return not compose(
            "exec", "-T", "worker", "test", "-f", "/data/paused-" + stage, check=False
        ).returncode

    wait(paused)
    print("SIGKILL after", stage, flush=True)
    start = time.monotonic()
    compose("kill", "-s", "SIGKILL", "worker")
    compose("start", "worker")
    return start


def get(client, path):
    return client.get(path).raise_for_status().json()


def execute(client, name, inputs):
    folder = ROOT / name
    mid, did = inputs["mid"], inputs["did"]
    base = "/api/matters/" + mid
    path = "/api/documents/" + did
    fault = name == "recovered"
    start = time.monotonic()
    assert len(get(client, base + "/inventory")["documents"]) == 38
    metrics = dict(inputs, reopen=time.monotonic() - start)
    if fault:
        compose(
            "exec",
            "-T",
            "worker",
            "sh",
            "-ec",
            "rm -f /data/paused-planned /data/paused-published; touch /data/pause-planned /data/pause-published",
        )
    start = time.monotonic()
    response = client.post(base + "/runs", json={"target_document_id": did})
    rid = response.raise_for_status().json()["run"]["id"]
    url = "/api/runs/" + rid
    save(folder / "run.json", dict(run_id=rid))
    print(name, rid, flush=True)

    def complete():
        run = get(client, url)["run"]
        if run["status"] in ("FAILED", "CANCELLED"):
            raise RuntimeError(run)
        return run if run["status"] == "COMPLETED" else None

    if fault:
        stopped = interrupt("planned")
        assert get(client, url + "/report")["checkpoint"] == 1
        second = interrupt("published")
        metrics["plan_crash_to_publish"] = second - stopped
    run = wait(complete)
    metrics["draft"] = time.monotonic() - start
    if fault:
        # Wait until Temporal has actually redelivered the unacknowledged activity.
        def acknowledged():
            result = compose(
                "exec",
                "-T",
                "temporal",
                "temporal",
                "workflow",
                "describe",
                "--workflow-id",
                rid,
                "--output",
                "json",
                check=False,
            )
            return (
                "WORKFLOW_EXECUTION_STATUS_COMPLETED" in result.stdout
                or '"COMPLETED"' in result.stdout
            )

        wait(acknowledged)
        metrics["publish_crash_to_ack"] = time.monotonic() - second
    history = get(client, path + "/history")
    save(folder / "Version_History.json", history)
    assert len(history["versions"]) == 2
    assert history["head"] == run["progress_json"]["version_id"]
    events = client.get(url + "/events").raise_for_status().text
    ids = [int(v) for v in re.findall(r"^id: (\d+)", events, re.M)]
    assert ids and sorted(set(ids)) == ids
    suffix = client.get(url + "/events", headers={"Last-Event-ID": str(ids[1])}).text
    assert [int(v) for v in re.findall(r"^id: (\d+)", suffix, re.M)] == ids[2:]
    metrics["events"] = len(ids)
    save(
        folder / "Events.json",
        [json.loads(s[6:]) for s in events.splitlines() if s.startswith("data: ")],
    )
    start = time.monotonic()
    review = get(client, path + "/versions/" + history["head"] + "/review")
    metrics["review"] = time.monotonic() - start
    meta = review["version"]["metadata_json"]
    save(folder / "Draft_Coverage.json", meta["coverage"])
    save(folder / "Citation_Report.json", meta["edits"])
    ledger = get(client, base + "/ledger")
    save(folder / "Deal_Integrity_Report.json", ledger)
    citation = meta["edits"][0]["citations"][0]
    assert get(client, citation["url"])["span"]["id"] == citation["span_id"]
    data = client.get(review["download_url"]).raise_for_status().content
    (folder / "Helioform_SPA_Redlined.docx").write_bytes(data)
    (folder / "Closing_Issues_List.md").write_bytes(
        client.get(base + "/closing-issues").raise_for_status().content
    )
    start = time.monotonic()
    export = client.post(
        path + "/exports", json=dict(version_id=history["head"], target_format="pdf")
    )
    pdf = (
        client.get(export.raise_for_status().json()["download_url"])
        .raise_for_status()
        .content
    )
    assert pdf.startswith(b"%PDF-")
    (folder / "Helioform_SPA.pdf").write_bytes(pdf)
    metrics["pdf"] = time.monotonic() - start
    save(folder / "Run_Summary.json", dict(run=run, metrics=metrics))
    return metrics


def load(folder, name):
    return json.loads((folder / (name + ".json")).read_text())


def normalize(text):
    return re.sub(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", "<id>", text)


def projections(folder):
    data = (folder / "Helioform_SPA_Redlined.docx").read_bytes()
    parts = unpack(data)
    ledger = load(folder, "Deal_Integrity_Report")
    operations = Counter()
    for row in load(folder, "Draft_Coverage"):
        operations[
            (
                row["paragraph"],
                row["offset"],
                row["original"],
                row.get("replacement"),
                row["disposition"],
            )
        ] += 1
    comments = [
        (n.get(W + "author"), normalize(project(n, True)))
        for n in parse(parts[COMMENTS])
    ]
    changes = [
        (n.tag, n.get(W + "author"), "".join(n.itertext()))
        for n in revisions(parse(parts[DOC]))
    ]
    citations = [
        (r["paragraph"], c["filename"], c["verbatim_quote"], c["locator"])
        for r in load(folder, "Citation_Report")
        for c in r["citations"]
    ]
    return dict(
        accepted=accept_all(data),
        rejected=reject_all(data),
        changes=changes,
        comments=comments,
        citations=citations,
        operations=operations,
        issues=sorted(normalize(i["description"]) for i in ledger["issues"]),
        facts=sorted(
            (f["fact_key"], str(f["normalized_value"])) for f in ledger["facts"]
        ),
    )


def compare():
    a, b = (projections(ROOT / name) for name in ("reference", "recovered"))
    result = dict(
        matching={k: a[k] == b[k] for k in a},
        decisions=a["operations"].total(),
        lost=(a["operations"] - b["operations"]).total(),
        extra=(b["operations"] - a["operations"]).total(),
        citations=len(b["citations"]),
        accepted_sha256=sha256(b["accepted"].encode()).hexdigest(),
    )
    save(ROOT / "Recovery_Comparison.json", result)
    assert all(result["matching"].values()), result


def restart(client, inputs):
    base = "/api/matters/" + inputs["mid"]
    path = "/api/documents/" + inputs["did"] + "/history"
    before = [
        get(client, p)
        for p in (base + "/inventory", base + "/ledger", base + "/runs", path)
    ]
    start = time.monotonic()
    running = compose(
        "--profile", "reliability", "ps", "--services", "--status", "running"
    )
    services = sorted(
        set(running.stdout.split())
        & {"api", "peer", "postgres", "temporal", "worker", "onlyoffice"}
    )
    assert {"postgres", "api", "temporal", "worker"} <= set(services)
    compose("--profile", "reliability", "restart", *services)
    wait(lambda: client.get("/_health").is_success)
    assert before == [
        get(client, p)
        for p in (base + "/inventory", base + "/ledger", base + "/runs", path)
    ]
    elapsed = time.monotonic() - start
    folder = ROOT / "recovered"
    citations = load(folder, "Citation_Report")
    refs = {
        (c["url"], c["verbatim_quote"])
        for entry in citations
        for c in entry["citations"]
    }
    for url, quote in refs:
        span = (
            client.get(url, params={"quote": quote}).raise_for_status().json()["span"]
        )
        assert url.endswith(span["id"])
    head = before[3]["head"]
    doc = "/api/documents/" + inputs["did"]
    raw = client.get("/api/download/" + head).raise_for_status().content
    assert raw == (folder / "Helioform_SPA_Redlined.docx").read_bytes()
    result = client.post(
        doc + "/exports", json={"version_id": head, "target_format": "pdf"}
    )
    pdf = client.get(
        result.raise_for_status().json()["download_url"]
    ).raise_for_status()
    assert pdf.content == (folder / "Helioform_SPA.pdf").read_bytes()
    save(
        ROOT / "Restart_Report.json",
        dict(
            status="PASS",
            services=services,
            seconds_to_reopen=elapsed,
            citation_lookups=len(refs),
            identical_word=True,
            identical_pdf=True,
            head=head,
        ),
    )
    return elapsed


def run(inputs):
    with httpx.Client(base_url=URL, timeout=600) as client:
        compose("restart", "api")
        wait(lambda: client.get("/_health").is_success)
        metrics = {}
        for name, item in zip(("reference", "recovered"), inputs):
            metrics[name] = execute(client, name, item)
        compare()
        metrics["restart"] = restart(client, inputs[-1])
        save(ROOT / "Performance_Report.json", metrics)


if __name__ == "__main__":
    try:
        compose("up", "-d", "--build", "api", "worker")
        wait(lambda: httpx.get(URL + "/_health").is_success)
        run(ingest())
    except Exception as exc:
        save(ROOT / "status.json", dict(status="FAIL", reason=str(exc)))
        raise
    save(ROOT / "status.json", dict(status="PASS"))
