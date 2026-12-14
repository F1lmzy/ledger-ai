import { useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  BookOpen,
  ChevronRight,
  Files,
  FilePlus2,
  Play,
  RefreshCw,
  Scale,
  X,
  Activity,
  TriangleAlert,
  PanelsTopLeft,
} from "lucide-react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api, lookup, upload } from "./api";
import { Paper, Facts, Issues } from "./Drawer";
import { Source } from "./Source";
import { Editor } from "./Editor";
import { active, useTimeline } from "./Timeline";
import "./style.css";

function Brand() {
  return (
    <a className="brand" href="./">
      <BookOpen /> Ledger
    </a>
  );
}
function Home() {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  return (
    <main className="home">
      <nav>
        <Brand />
        <small>Drafting workbench</small>
      </nav>
      <div className="welcome">
        <section>
          <small>Legal workspace</small>
          <h1>Start with a matter.</h1>
          <p>Keep a draft, its sources and your review decisions together.</p>
          <form
            className="space-y-4"
            onSubmit={async (e) => {
              e.preventDefault();
              const value = String(
                new FormData(e.currentTarget).get("matter"),
              ).trim();
              if (!value) return;
              setBusy(true);
              try {
                const id = open
                  ? value
                  : (await api<C.MatterResponse>("matters", { name: value }))
                      .matter.id;
                location.search = new URLSearchParams({
                  matter: id,
                }).toString();
              } catch (err) {
                setError(String(err));
                setBusy(false);
              }
            }}
          >
            <label>
              {open ? "Matter ID" : "Matter name"}
              <input
                className="mt-2 w-full"
                key={String(open)}
                name="matter"
                placeholder={
                  open ? "Paste the matter ID" : "e.g. Helioform Series A"
                }
                required
                maxLength={255}
              />
            </label>
            <button className="primary w-full" disabled={busy}>
              {open ? "Open matter" : "Create matter"} <ChevronRight />
            </button>
            {error && <p role="alert">{error}</p>}
          </form>
          <button
            className="link"
            disabled={busy}
            onClick={() => {
              setOpen(!open);
              setError("");
            }}
          >
            {open ? "Create a new matter" : "Open an existing matter"}
          </button>
        </section>
        <aside>
          <Scale size={42} strokeWidth={1.3} />
          <h2>From source to redline</h2>
          <p>
            <b>01</b> Add a Word or Excel draft.
          </p>
          <p>
            <b>02</b> Upload supporting documents.
          </p>
          <p>
            <b>03</b> Review changes against cited evidence.
          </p>
        </aside>
      </div>
    </main>
  );
}

function Add({
  target,
  disabled,
  add,
}: {
  target: boolean;
  disabled: boolean;
  add: (files: File[], target: boolean) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  return (
    <>
      <input
        hidden
        ref={input}
        type="file"
        multiple={!target}
        accept={target ? ".docx,.xlsx" : ".docx,.xlsx,.pdf"}
        onChange={(e) => {
          const files = Array.from(e.target.files ?? []);
          e.target.value = "";
          if (files.length) add(files, target);
        }}
      />
      <button disabled={disabled} onClick={() => input.current?.click()}>
        {target ? <FilePlus2 /> : <Files />}
        {target ? "Add draft" : "Add sources"}
      </button>
    </>
  );
}

function ExportResult({ output }: { output: C.ExportDocumentResponse }) {
  return (
    <article>
      <a href={output.download_url}>
        Download {output.target_format.toUpperCase()}
      </a>
      {output.conversion_report && (
        <details>
          <summary>
            Fidelity report · {output.conversion_report.losses.length} losses
          </summary>
          <pre>{JSON.stringify(output.conversion_report, null, 2)}</pre>
        </details>
      )}
    </article>
  );
}

const tabs = {
  Integrity: Scale,
  Issues: TriangleAlert,
  Activity: Activity,
  Files: Files,
};
type Tab = keyof typeof tabs | "Citation";
function Workspace({ mid }: { mid: string }) {
  const base = "matters/" + encodeURIComponent(mid);
  const [inventory, setInventory] = useState<C.MatterInventoryResponse>();
  const [ledger, setLedger] = useState<C.MatterLedgerResponse>();
  const [selected, select] = useState("");
  const docs = inventory?.documents ?? [];
  const document =
    docs.find((d) => d.id === selected) ??
    docs.find((d) => d.role.startsWith("target_")) ??
    docs[0];
  const id = document?.id;
  const version = document?.head_version_id;
  const [review, setReview] = useState<C.DocumentReviewResponse>();
  const [branch, setBranch] = useState<C.DocumentVersion>();
  const [source, setSource] = useState<C.SpanDetailResponse>();
  const [output, setOutput] = useState<C.ExportDocumentResponse>();
  const [tab, setTab] = useState<Tab>("Integrity");
  const [focus, setFocus] = useState("");
  const [run, setRun] = useState<C.WorkflowRun | null>(null);
  const [mode, setMode] = useState("full");
  const [error, setError] = useState("");
  const [pending, setPending] = useState<File[]>([]);
  const latestDraft = useRef<File | null>(null);
  const queue = useRef<{ file: File; draft: boolean }[]>([]);
  const workers = useRef(0);
  const [busy, setBusy] = useState(false);
  const [revision, bump] = useState(0);
  const refresh = useCallback(() => bump((r) => r + 1), []);
  const { events, message } = useTimeline(run, setRun, refresh);
  const target = document?.role.startsWith("target_");
  const uploadsLocked = busy || !!branch || !!active(run);
  const working = busy || pending.length > 0;
  const locked = uploadsLocked || pending.length > 0;

  useEffect(() => {
    const ctrl = new AbortController();
    Promise.all([
      api<C.MatterInventoryResponse>(
        base + "/inventory",
        undefined,
        ctrl.signal,
      ),
      api<C.MatterLedgerResponse>(base + "/ledger", undefined, ctrl.signal),
    ])
      .then(([inv, l]) => {
        setInventory(inv);
        setLedger(l);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setError(String(err));
      });
    return () => ctrl.abort();
  }, [base, revision]);

  useEffect(() => {
    setReview(undefined);
    setOutput(undefined);
    if (!id || !version) return;
    const ctrl = new AbortController();
    api<C.DocumentReviewResponse>(
      "documents/" + id + "/versions/" + version + "/review",
      undefined,
      ctrl.signal,
    )
      .then(setReview)
      .catch((err) => {
        if (!ctrl.signal.aborted) setError(String(err));
      });
    return () => ctrl.abort();
  }, [id, version, revision]);

  async function act(job: () => Promise<void>, reload = false) {
    setBusy(true);
    setError("");
    try {
      await job();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      if (reload) refresh();
    }
  }
  async function processNextUpload() {
    const job = queue.current.shift();
    if (!job) return;
    const { file, draft } = job;
    workers.current++;
    try {
      const result = await upload(mid, file, draft);
      if (file === latestDraft.current) select(result.document.id);
      refresh();
    } catch (err) {
      const message = file.name + ": " + err;
      setError((prev) => (prev ? prev + "; " + message : message));
    } finally {
      if (file === latestDraft.current) latestDraft.current = null;
      setPending((files) => files.filter((item) => item !== file));
      workers.current--;
      void processNextUpload();
    }
  }

  function add(files: File[], draft: boolean) {
    if (draft) latestDraft.current = files[0];
    setTab("Files");
    setPending((prev) => [...prev, ...files]);
    for (const file of files) {
      queue.current.push({ file, draft });
      if (workers.current < 3) void processNextUpload();
    }
  }
  const request = useRef(0);
  function jump(span: string, quote?: string, versionHint?: string) {
    const token = ++request.current;
    const hint = ledger?.evidence_links.find((l) => l.span_id === span)
      ?.metadata_json.version_id;
    setSource(undefined);
    setTab("Citation");
    setError("");
    lookup(span, docs, versionHint ?? hint, quote)
      .then((detail) => {
        if (token === request.current) setSource(detail);
      })
      .catch((err) => {
        if (token === request.current) {
          setError(String(err));
          setTab("Integrity");
        }
      });
  }
  function close() {
    setBranch(undefined);
    refresh();
  }
  const choose = (next: string) => {
    select(next);
    setOutput(undefined);
  };
  const format = document?.role.endsWith("pdf") ? "docx" : "pdf";
  async function exportDocument() {
    const result = await api<C.ExportDocumentResponse>(
      "documents/" + id + "/exports",
      { version_id: version, target_format: format },
    );
    setOutput(result);
  }
  const drawer = useRef<HTMLElement>(null);
  useEffect(() => {
    if (focus || tab === "Citation")
      drawer.current?.scrollIntoView({ block: "nearest" });
  }, [tab, focus]);
  const current = review?.version.id === version ? review : undefined;
  return (
    <main className="workspace">
      <nav>
        <Brand />
        <ChevronRight />
        <strong className="truncate flex-1">
          {inventory?.matter.name ?? "Opening matter…"}
        </strong>
        <button
          title="Refresh"
          aria-label="Refresh"
          onClick={() => {
            setError("");
            refresh();
          }}
        >
          <RefreshCw />
        </button>
        <Add target disabled={uploadsLocked} add={add} />
        <Add target={false} disabled={uploadsLocked} add={add} />
        <select
          aria-label="Run mode"
          disabled={locked}
          value={mode}
          onChange={(e) => setMode(e.target.value)}
        >
          <option value="full">Full review</option>
          <option value="audit_only">Audit only</option>
          <option value="draft_only">Draft only</option>
        </select>
        <button
          className="primary"
          disabled={!target || locked}
          onClick={() =>
            act(async () => {
              const response = await api<C.RunResponse>(base + "/runs", {
                mode,
                target_document_id: id,
              });
              setRun(response.run);
              setTab("Activity");
            })
          }
        >
          <Play />
          {active(run) ? run?.status : "Run"}
        </button>
      </nav>
      {active(run) && <header>{run?.current_phase || "Starting draft…"}</header>}
      {run?.status === "FAILED" && <header role="alert">{run.error_message || "Draft failed"}</header>}
      {run?.status === "COMPLETED" && run.progress_json?.edits !== undefined && (
        <header>
          <strong>Requires counsel review</strong>
          <span>{String(run.progress_json.edits)} edits · {String(run.progress_json.open_comments)} open comments · {String(run.progress_json.rejected)} rejected</span>
          <button onClick={() => setTab("Issues")}>
            {ledger?.issues.filter(i => i.state === "OPEN" && i.severity === "BLOCKING").length ?? 0} blocking issues
          </button>
          <a href={"/api/" + base + "/closing-issues"} download>Closing issues list</a>
        </header>
      )}
      {pending.length > 0 && (
        <header role="status">
          Uploading and indexing {pending[0].name}
          {pending.length > 1 && ` and ${pending.length - 1} more`}… Keep this tab
          open. You can add more files during OCR.
        </header>
      )}
      {error && (
        <header role="alert">
          {error}
          <button aria-label="Dismiss" onClick={() => setError("")}>
            <X />
          </button>
        </header>
      )}
      <div className="split">
        <div className="draft">
          <div className="bar">
            <select
              className="flex-1 min-w-32"
              aria-label="Document"
              value={id ?? ""}
              disabled={!id || !!branch || working}
              onChange={(e) => choose(e.target.value)}
            >
              {!id && <option>Documents</option>}
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename}
                </option>
              ))}
            </select>
            {branch ? (
              <button onClick={close}>Back to review</button>
            ) : (
              <>
                {current?.download_url && (
                  <a href={current.download_url} download={current.document.filename}>Download</a>
                )}
                {target && current && (
                  <button
                    disabled={locked}
                    onClick={() => setBranch(current.version)}
                  >
                    <PanelsTopLeft /> Edit branch
                  </button>
                )}
                {version && (
                  <button disabled={working} onClick={() => act(exportDocument)}>
                    Export {format.toUpperCase()}
                  </button>
                )}
              </>
            )}
          </div>
          {output && <ExportResult output={output} />}
          <div className="scroll">
            {branch ? (
              <Editor
                document_id={branch.document_id}
                version_id={branch.id}
                close={close}
              />
            ) : current ? (
              <Paper
                review={current}
                jump={jump}
                issue={(s) => {
                  setFocus(s);
                  setTab("Issues");
                }}
              />
            ) : (
              <div className="empty">
                <Files size={36} />
                <h2>
                  {id ? "Document preview pending" : "Add your first draft"}
                </h2>
                <p>
                  {id
                    ? "Use Refresh to retry."
                    : "Start with a .docx or .xlsx file."}
                </p>
              </div>
            )}
          </div>
        </div>
        <aside ref={drawer} className="drawer">
          <div className="bar">
            {Object.entries(tabs).map(([name, Icon]) => (
              <button
                key={name}
                aria-pressed={tab === name}
                onClick={() => {
                  request.current++;
                  setFocus("");
                  setTab(name as Tab);
                }}
              >
                <Icon />
                {name}
                {name === "Issues" &&
                  " " +
                    (ledger?.issues.filter((i) => i.state === "OPEN").length ??
                      0)}
              </button>
            ))}
          </div>
          <div
            className="scroll p-5"
            key={tab + focus + (source?.span.id ?? "")}
          >
            {tab === "Citation" &&
              (source ? <Source detail={source} /> : <p>Locating evidence…</p>)}
            {tab === "Integrity" && ledger && (
              <>
                <h2>Deal integrity</h2>
                <Facts ledger={ledger} jump={jump} />
              </>
            )}
            {tab === "Issues" && ledger && (
              <Issues
                ledger={ledger}
                jump={jump}
                resolve={(job) => act(job, true)}
                busy={working}
                focus={focus}
              />
            )}
            {tab === "Activity" && (
              <>
                <h2>{run?.status ?? "No runs this session"}</h2>
                <p>{message || run?.error_message || run?.current_phase}</p>
                {events.map((e) => (
                  <article key={e.id}>
                    <small>{new Date(e.created_at).toLocaleTimeString()}</small>
                    <strong>{e.event_type}</strong>
                    <pre>
                      {JSON.stringify(e.redacted_payload_json, null, 2)}
                    </pre>
                  </article>
                ))}
              </>
            )}
            {tab === "Files" && (
              <>
                <small>Matter ID</small>
                <p>{mid}</p>
                {inventory?.missing_sources.map((s) => (
                  <p className="warning" key={s}>
                    Missing: {s}
                  </p>
                ))}
                {docs.map((d) => (
                  <article key={d.id}>
                    <small>{d.role.replace("_", " ")}</small>
                    <button
                      className="link"
                      disabled={working || !!branch}
                      onClick={() => choose(d.id)}
                    >
                      {d.filename}
                    </button>
                    <p>{d.execution_audit.status.replaceAll("_", " ")}</p>
                    {d.execution_audit.notes}
                  </article>
                ))}
              </>
            )}
          </div>
        </aside>
      </div>
    </main>
  );
}
const mid = new URLSearchParams(location.search).get("matter");
createRoot(document.getElementById("root")!).render(
  mid ? <Workspace mid={mid} /> : <Home />,
);
