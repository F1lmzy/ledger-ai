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
  History as HistoryIcon,
  GitBranch,
  ListChecks,
  ShieldCheck,
  FileText,
} from "lucide-react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api, lookup, upload } from "./api";
import { Ingestions, useIngestions } from "./Ingestions";
import { Paper, Facts, Issues } from "./Drawer";
import type { Term } from "./InlineBlocker";
import type { ProposalSet } from "./IssueActions";
import { Approval, useReadiness, type Blocker } from "./Approval";
import { Queue } from "./Queue";
import { Source } from "./Source";
import { Editor, type OfficeSession } from "./Editor";
import { ReviewHistory, type History } from "./History";
import { active, useTimeline } from "./Timeline";
import { Advice, type Policy } from "./Advice";
import { ModelSettings } from "./ModelSettings";
import { SourceControlTree } from "./SourceControl";
import { AgentEventFeed, LiveRunBanner } from "./AgentStream";
import { WorkbookEditor, type WorkbookOp } from "./Workbook";
import { PdfEditor } from "./PdfEditor";
import { WordPages } from "./WordPages";
import "./style.css";

type Session = {
  policy?: Policy;
  name: string;
  organization: string;
  organizations: string[];
  administrator: boolean;
  native_editor?: boolean;
  async_ingestion?: boolean;
  local: boolean;
};

function useSession() {
  const [session, set] = useState<Session>();
  const reload = useCallback(() => {
    api<Session>("me")
      .then(set)
      .catch(() => {});
  }, []);
  useEffect(() => {
    reload();
  }, [reload]);
  return { session, reload };
}

function Identity({ session }: { session?: Session }) {
  if (!session) return null;
  return (
    <small>
      {session.name} ·{" "}
      {session.organizations.length === 1 ? (
        session.organization
      ) : (
        <select
          aria-label="Organization"
          value={session.organization}
          onChange={(e) => {
            document.cookie =
              "organization=" +
              encodeURIComponent(e.target.value) +
              "; Path=/; SameSite=Strict";
            location.assign("/");
          }}
        >
          {session.organizations.map((o) => (
            <option key={o}>{o}</option>
          ))}
        </select>
      )}
    </small>
  );
}

function Brand() {
  return (
    <a className="brand" href="./">
      <BookOpen /> Ledger
    </a>
  );
}
function Home() {
  const { session, reload: reloadSession } = useSession();
  const [query, search] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [open, setOpen] = useState(false);
  const [recent, list] = useState<
    {
      id: string;
      name: string;
      role: string;
      active: number;
      documents: number;
      updated_at: string;
    }[]
  >([]);
  useEffect(() => {
    api<typeof recent>("matters")
      .then((rows) => {
        if (Array.isArray(rows)) list(rows);
      })
      .catch(() => setError("Matter list unavailable. Refresh to retry."));
  }, []);
  return (
    <main className="home">
      <nav>
        <Brand />
        <Identity session={session} />
        <ModelSettings onUpdated={reloadSession} />
        {session?.local && (
          <select
            aria-label="Local sign in"
            value={session.name.toLowerCase()}
            onChange={(e) => {
              document.cookie = "organization=; Max-Age=0; Path=/";
              document.cookie =
                "local_user=" + e.target.value + "; Path=/; SameSite=Strict";
              location.reload();
            }}
          >
            {["partner", "counsel", "viewer", "joint", "admin", "birch"].map(
              (u) => (
                <option key={u}>{u}</option>
              ),
            )}
          </select>
        )}
      </nav>
      <div className="welcome">
        <section>
          <small>Legal workspace</small>
          <h1>Start with a matter.</h1>
          <p>Keep a draft, its sources and your review decisions together.</p>
          {session?.administrator === false ? (
            <p>Choose an assigned matter below.</p>
          ) : (
            <>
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
                      : (
                          await api<C.MatterResponse>("matters", {
                            name: value,
                          })
                        ).matter.id;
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
            </>
          )}
          {recent.length > 0 && (
            <div className="max-h-60 overflow-auto">
              <h2>Recent matters</h2>
              <input
                aria-label="Search matters"
                placeholder="Search matters"
                value={query}
                onChange={(e) => search(e.target.value)}
              />
              {recent
                .filter((m) =>
                  m.name.toLowerCase().includes(query.toLowerCase()),
                )
                .map((m) => (
                  <article key={m.id}>
                    <a href={"?matter=" + m.id}>{m.name}</a>
                    <small>
                      {m.role} · {m.documents} files · {m.active} active ·{" "}
                      {new Date(m.updated_at).toLocaleString()}
                    </small>
                  </article>
                ))}
            </div>
          )}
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
            <b>03</b> Review citations and proposed edits.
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
        Download {output.target_format.toUpperCase()} · review draft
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
  "Source Control": GitBranch,
  History: HistoryIcon,
  Queue: ListChecks,
  Approval: ShieldCheck,
};
type Tab = keyof typeof tabs | "Citation" | "Document";
function PanelTabs({ tab, word, status, issues, show }: {
  tab: Tab; word: boolean; status: string; issues: number; show: (tab: Tab) => void;
}) {
  return (
    <div className="panel-tabs">
      <button aria-pressed={tab === "Document"} onClick={() => show("Document")}>
        <FileText /> Document
      </button>
      {Object.entries(tabs).map(([name, Icon]) => {
        if (word && name === "Approval") return null;
        return (
          <button key={name} aria-pressed={tab === name}
            onClick={() => show(tab === name ? "Document" : name as Tab)}>
            <Icon /> {name}{name === "Issues" && " " + issues}
          </button>
        );
      })}
      {word && (
        <button className="release-status" aria-pressed={tab === "Approval"} onClick={() => show("Approval")}>
          <ShieldCheck /> Review draft · {status}
        </button>
      )}
    </div>
  );
}

function Workspace({ mid }: { mid: string }) {
  const { session, reload: reloadSession } = useSession();
  const [role, setRole] = useState<string>();
  const [accessLoaded, setAccessLoaded] = useState(false);
  useEffect(() => {
    api<{ id: string; role: string }[]>("matters")
      .then((rows) => setRole(rows.find((row) => row.id === mid)?.role))
      .catch(() => {})
      .finally(() => setAccessLoaded(true));
  }, [mid]);
  const readOnly = role === "viewer";
  const base = "matters/" + encodeURIComponent(mid);
  const [inventory, setInventory] = useState<C.MatterInventoryResponse>();
  const [ledger, setLedger] = useState<C.MatterLedgerResponse>();
  const [proposals, setProposals] = useState<ProposalSet[]>([]);
  const params = new URLSearchParams(location.search);
  const [selected, select] = useState(params.get("doc") ?? "");
  const [pinned, pin] = useState(params.get("version") ?? "");
  const [history, setHistory] = useState<History>();
  const [runs, setRuns] = useState<
    (C.WorkflowRun & { base_version?: string })[]
  >([]);
  const docs = inventory?.documents ?? [];
  const document =
    docs.find((d) => d.id === selected) ??
    docs.find((d) => d.role.startsWith("target_")) ??
    docs[0];
  const id = document?.id;
  const version = pinned || document?.head_version_id;
  const [review, setReview] = useState<C.DocumentReviewResponse>();
  const [office, setOffice] = useState<OfficeSession>();
  const [wordView, setWordView] = useState<"review" | "pages">("review");
  const [source, setSource] = useState<C.SpanDetailResponse & { matched: boolean; quote?: string }>();
  const [output, setOutput] = useState<C.ExportDocumentResponse>();
  const [evidence] = useState(params.get("evidence"));
  const initialTab = params.get("tab");
  const [tab, setTab] = useState<Tab>(
    initialTab && Object.hasOwn(tabs, initialTab) ? (initialTab as Tab) : "Document",
  );
  const [focus, setFocus] = useState("");
  const [run, setRun] = useState<C.WorkflowRun | null>(null);
  const [mode, setMode] = useState("full");
  const [instruction, setInstruction] = useState("");
  const policy = session?.policy;
  const [error, setError] = useState("");
  const [pending, setPending] = useState<File[]>([]);
  const latestDraft = useRef<File | null>(null);
  const queue = useRef<{ file: File; draft: boolean }[]>([]);
  const workers = useRef(0);
  const registered = useRef(false);
  const [busy, setBusy] = useState(false);
  const [revision, bump] = useState(0);
  const [ledgerRevision, bumpLedger] = useState(0);
  const refresh = useCallback(() => bump((r) => r + 1), []);
  const refreshLedger = useCallback(() => bumpLedger((r) => r + 1), []);
  const [updating, setUpdating] = useState(false);
  const [savedHead, setSavedHead] = useState("");
  const ingestion = useIngestions(base, !!session?.async_ingestion, refresh);
  const indexing = pending.length > 0 || ingestion.processing;
  useEffect(() => {
    if (ingestion.selectedDraft) {
      select(ingestion.selectedDraft);
      pin("");
    }
  }, [ingestion.selectedDraft]);
  const { events, message } = useTimeline(run, setRun, refresh);
  const editable = !readOnly && document?.role.startsWith("target_");
  const isExcel = !!document?.role.endsWith("_xlsx");
  const isPdf = !!document?.role.endsWith("pdf");
  const isWord = !!document?.role.endsWith("docx");
  const isTargetExcel = document?.role === "target_xlsx";
  useEffect(() => {
    if (isTargetExcel && mode !== "audit_only") setMode("audit_only");
  }, [isTargetExcel, mode]);
  const word = document?.role === "target_docx";
  const checklist = tab === "Approval" && !pinned;
  const checkWord = word && !indexing && (checklist || session?.async_ingestion === false);
  const readiness = useReadiness(checkWord ? id : undefined, revision + ledgerRevision, checklist);

  function openBlocker({ evidence, reason, document: owner }: Blocker) {
    if (owner) {
      choose(owner);
      if (reason === "open_branch") pin(evidence);
      setTab("History");
    } else if (ledger?.issues.some(i => i.id === evidence)) {
      setFocus(evidence);
      setTab("Issues");
    } else if (reason === "unverified_reading") {
      jump(evidence);
    } else if (evidence === id) {
      window.open("/api/" + base + "/financing-preview", "_blank", "noopener");
    } else {
      if (ledger?.facts.some(f => f.id === evidence)) setTab("Integrity");
      requestAnimationFrame(() => {
        const element = window.document.getElementById(evidence);
        if (!element) return;
        element.tabIndex = -1;
        element.focus();
        element.scrollIntoView({ block: "center" });
      });
    }
  }
  const distributionStatus = readiness && readiness.version === version
    ? readiness.status.replaceAll("_", " ")
    : "not verified";
  const uploadsLocked = readOnly || busy || !!office || !!active(run);
  const working = busy || indexing;
  const locked = uploadsLocked || indexing || updating;

  useEffect(() => {
    const query = new URLSearchParams({ matter: mid, tab });
    if (evidence && (tab === "Citation" || !request.current)) query.set("evidence", evidence);
    if (id) query.set("doc", id);
    if (pinned) query.set("version", pinned);
    if (run) query.set("run", run.id);
    window.history.replaceState(null, "", "?" + query);
  }, [mid, id, pinned, tab, run?.id]);

  const initialRun = useRef(params.get("run"));
  useEffect(() => {
    const ctrl = new AbortController();
    api<C.WorkflowRun[]>(base + "/runs", undefined, ctrl.signal)
      .then((rows) => {
        if (!Array.isArray(rows)) return;
        setRuns(rows);
        setRun(
          (prev) =>
            prev ??
            rows.find((r) => r.id === initialRun.current) ??
            rows[0] ??
            null,
        );
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [base, revision]);

  useEffect(() => {
    setHistory(undefined);
    if (!id || tab !== "History") return;
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const load = () =>
      api<History>("documents/" + id + "/history", undefined, ctrl.signal)
        .then((h) => {
          if (h?.versions && !ctrl.signal.aborted) setHistory(h);
        })
        .catch(() => {})
        .finally(() => {
          if (!ctrl.signal.aborted) timer = setTimeout(load, 5000);
        });
    void load();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [id, revision, tab]);

  useEffect(() => {
    const ctrl = new AbortController();
    api<C.MatterInventoryResponse>(base + "/inventory", undefined, ctrl.signal)
      .then((inv) => {
        if (!ctrl.signal.aborted) setInventory(inv);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setError(String(err));
      });
    return () => ctrl.abort();
  }, [base, revision, ingestion.inventoryRevision]);

  useEffect(() => {
    const ctrl = new AbortController();
    api<C.MatterLedgerResponse>(base + "/ledger", undefined, ctrl.signal)
      .then((next) => {
        if (!ctrl.signal.aborted) setLedger(next);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setError(String(err));
      });
    return () => ctrl.abort();
  }, [base, revision, ledgerRevision]);

  useEffect(() => {
    if (tab !== "Issues") {
      setProposals([]);
      return;
    }
    const ctrl = new AbortController();
    api<{ proposals: ProposalSet[] }>(base + "/proposals", undefined, ctrl.signal)
      .then((p) => {
        if (!ctrl.signal.aborted) setProposals(p.proposals ?? []);
      })
      .catch(() => {});
    return () => ctrl.abort();
  }, [base, revision, ledgerRevision, tab]);

  useEffect(() => {
    setOutput(undefined);
    setWordView("review");
  }, [id, version]);

  useEffect(() => {
    if (!id || !version) return;
    const ctrl = new AbortController();
    api<C.DocumentReviewResponse>(
      "documents/" + id + "/versions/" + version + "/review",
      undefined,
      ctrl.signal,
    )
      .then(next => {
        if (!ctrl.signal.aborted) setReview(next);
      })
      .catch((err) => {
        if (!ctrl.signal.aborted) setError(String(err));
      })
      .finally(() => {
        if (ctrl.signal.aborted) return;
        setUpdating(false);
        setSavedHead("");
      });
    return () => ctrl.abort();
  }, [id, version, revision]);

  async function act(job: () => Promise<void>, reload = false) {
    setBusy(true);
    setError("");
    try {
      await job();
      return true;
    } catch (err) {
      setError(String(err));
      return false;
    } finally {
      setBusy(false);
      if (reload) refresh();
    }
  }
  async function actLedger(job: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await job();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
      if (review?.edit_dependencies) {
        setUpdating(true);
        refresh();
      } else refreshLedger();
    }
  }
  async function processNextUpload() {
    const job = queue.current.shift();
    if (!job) return;
    const { file, draft } = job;
    workers.current++;
    try {
      const result = await upload(mid, file, draft);
      if ("token" in result) {
        ingestion.track(result.token, file.name, file === latestDraft.current);
      } else {
        registered.current = true;
        if (file === latestDraft.current) choose(result.document.id);
      }
    } catch (err) {
      const message = file.name + ": " + err;
      setError((prev) => (prev ? prev + "; " + message : message));
    } finally {
      if (file === latestDraft.current) latestDraft.current = null;
      setPending((files) => files.filter((item) => item !== file));
      workers.current--;
      if (queue.current.length > 0) void processNextUpload();
      else if (!workers.current && registered.current) {
        registered.current = false;
        refresh();
      }
    }
  }

  function add(files: File[], draft: boolean) {
    if (draft) {
      latestDraft.current = files[0];
      ingestion.draft.current = undefined;
    }
    setTab("Files");
    setPending((prev) => [...prev, ...files]);
    for (const file of files) {
      queue.current.push({ file, draft });
      const transferLimit = session?.async_ingestion ? 3 : 2;
      if (workers.current < transferLimit) void processNextUpload();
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
    lookup(span, versionHint ? [] : docs, versionHint ?? hint, quote)
      .then((detail) => {
        if (token === request.current) setSource({ ...detail, quote });
      })
      .catch((err) => {
        if (token === request.current) {
          setError(String(err));
          setTab("Integrity");
        }
      });
  }
  useEffect(() => {
    if (!evidence) return;
    const token = ++request.current;
    setTab("Citation");
    api<{ version: string; span: string }>(base + "/evidence/" + encodeURIComponent(evidence))
      .then(ref => lookup(ref.span, [], ref.version))
      .then(detail => {
        if (request.current === token) setSource({ ...detail, matched: false });
      })
      .catch(() => {
        if (request.current !== token) return;
        setError("Evidence unavailable. Check your matter access.");
        setTab("Integrity");
      });
  }, [base, evidence]);

  function close() {
    setOffice(undefined);
    setTab("History");
    refresh();
  }
  const choose = (next: string) => {
    select(next);
    pin("");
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
  function showPanel(next: Tab) {
    request.current++;
    setFocus("");
    setTab(next);
  }

  function reviewFill(anchor: string, approved: boolean) {
    void act(async () => {
      const result = await api<{ approved_fill_anchors: string[] }>(
        `documents/${id}/versions/${version}/fill-review`, { anchor, approved },
      );
      setReview(prev => prev?.version.id === version && prev
        ? { ...prev, approved_fill_anchors: result.approved_fill_anchors } : prev);
      refreshLedger();
    });
  }

  function applyInstruction(
    clause: C.ClauseReviewItem, instruction: string,
    assumptions?: Record<string, string>, terms?: Term[],
  ) {
    return act(async () => {
      if (terms?.length && current?.edit_dependencies) {
        const text = Array.from(clause.accepted_text);
        for (const term of terms.slice().reverse()) {
          text.splice(term.start, Array.from(term.expected).length, term.value);
        }
        const saved = await api<C.DocumentVersion>("documents/" + id + "/edits", {
          operation_id: crypto.randomUUID(), base: version, anchor: clause.anchor.id,
          expected: clause.accepted_text, replacement: text.join(""), terms,
          author: session?.name || "Counsel", dependencies: current.edit_dependencies,
        });
        setSavedHead(saved.id);
        setInventory(prev => prev && ({
          ...prev,
          documents: prev.documents.map(doc => doc.id === id ? { ...doc, head_version_id: saved.id } : doc),
        }));
        setUpdating(true);
        refresh();
        return;
      }
      const query = policy ? "?policy_revision=" + policy.revision : "";
      const response = await api<C.RunResponse>(base + "/runs" + query, {
        instruction: instruction.trim(), mode: "draft_only", target_document_id: id,
        authorized_assumptions: assumptions,
      });
      setRun(response.run);
    });
  }

  const drawer = useRef<HTMLElement>(null);
  useEffect(() => {
    if (tab === "Document") return;
    function dismiss(event: KeyboardEvent) {
      if (window.document.querySelector(".word-note:popover-open")) return;
      if (event.key === "Escape" && !event.defaultPrevented) showPanel("Document");
    }
    window.addEventListener("keydown", dismiss);
    return () => window.removeEventListener("keydown", dismiss);
  }, [tab]);

  useEffect(() => {
    if (focus || tab === "Citation")
      drawer.current?.scrollIntoView({ block: "nearest" });
  }, [tab, focus]);
  const current = review?.version.id === version ? review : undefined;
  // Keep other clauses' unsent inputs mounted while loading a saved term revision.
  const savingTerms = savedHead === version && review?.document.id === id && updating;
  const paper = current ?? (savingTerms ? review : undefined);
  const canReview = !!editable && word && !pinned && !!paper && accessLoaded;
  const baseVersion = runs.find((r) => r.id === run?.id)?.base_version;
  const runAction = (verb: string) =>
    run &&
    act(
      async () =>
        setRun(await api<C.WorkflowRun>("runs/" + run.id + "/" + verb, {})),
      true,
    );
  return (
    <main className="workspace">
      <nav>
        <Brand />
        <Identity session={session} />
        <small>{role}</small>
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
        {!readOnly && <ModelSettings disabled={!!active(run)} onUpdated={reloadSession} />}
        <select
          aria-label="Run mode"
          disabled={locked}
          value={mode}
          onChange={(e) => setMode(e.target.value)}
        >
          <option value="full" disabled={isTargetExcel}>
            Full review{isTargetExcel ? " (Word only)" : ""}
          </option>
          <option value="audit_only">Audit only</option>
          <option value="draft_only" disabled={isTargetExcel}>
            Draft only{isTargetExcel ? " (use workbook editor)" : ""}
          </option>
        </select>
        <button
          className="primary"
          disabled={!editable || locked || !!pinned}
          onClick={() =>
            act(async () => {
              const query = instruction && policy ? "?policy_revision=" + policy.revision : "";
              const response = await api<C.RunResponse>(base + "/runs" + query, {
                instruction: instruction.trim() || undefined,
                mode,
                target_document_id: id,
              });
              setInstruction("");
              setRun(response.run);
              setTab("Activity");
            })
          }
        >
          <Play />
          {active(run) ? run?.status : "Run"}
        </button>
      </nav>
      {policy && !readOnly && (
        <header className="instruction-bar flex-wrap">
          <label htmlFor="instruction">Drafting instruction</label>
          <input
            id="instruction"
            className="flex-1 min-w-48"
            placeholder="Optional · advisory only, not an assumption"
            disabled={locked || policy.text === "disabled"}
            maxLength={2000}
            value={instruction}
            onChange={(event) => setInstruction(event.target.value)}
          />
          <small>
            Text: {policy.text === "replay" ? "offline replay" : policy.text}
            {" "}{policy.model} · OCR: {policy.ocr === "replay" ? "offline replay" : `live (${policy.ocr})`}
          </small>
        </header>
      )}
      {pinned && (
        <header>
          Historical or branch version · v{current?.version.version_num}{" "}
          <button onClick={() => pin("")}>Return to canonical</button>
        </header>
      )}
      {history && history.head !== document?.head_version_id && (
        <header>
          Another session updated the draft.{" "}
          <button onClick={refresh}>Load changes</button>
        </header>
      )}
      {active(run) && (
        <header>{run?.current_phase || "Starting draft…"}</header>
      )}
      {run?.status === "FAILED" && (
        <header role="alert">{run.error_message || "Draft failed"}</header>
      )}
      {run && active(run) && (
        <LiveRunBanner
          run={run}
          events={events}
          onOpenActivity={() => setTab("Activity")}
        />
      )}
      {run?.status === "COMPLETED" &&
        run.progress_json?.edits !== undefined && (
          <header>
            <strong>Requires counsel review</strong>
            <span>
              Last run: {String(run.progress_json.edits)} edits ·{" "}
              {String(run.progress_json.open_comments ?? 0)} comments ·{" "}
              {String(run.progress_json.rejected ?? 0)} rejected
            </span>
            <button onClick={() => setTab("Issues")}>
              {ledger?.issues.filter(
                (i) => i.state === "OPEN" && i.severity === "BLOCKING",
              ).length ?? 0}{" "}
              blocking issues
            </button>
            <a href={"/api/" + base + "/closing-issues"} download>
              Closing issues list
            </a>
          </header>
        )}
      {pending.length > 0 && (
        <header role="status">
          Uploading {pending[0].name}
          {pending.length > 1 && ` and ${pending.length - 1} more`}… Keep this
          tab open until transfers finish.
        </header>
      )}
      <Ingestions jobs={ingestion.jobs} unavailable={ingestion.unavailable} />
      {error && (
        <header role="alert">
          {error}
          <button aria-label="Dismiss" onClick={() => setError("")}>
            <X />
          </button>
        </header>
      )}
      <PanelTabs
        tab={tab}
        word={word}
        status={pinned ? "Historical view" : "Distribution: " + distributionStatus}
        issues={ledger?.issues.filter(i => i.state === "OPEN").length ?? 0}
        show={showPanel}
      />
      <div className={tab === "Document" ? "split document-only" : "split"}>
        <div className="draft">
          <div className="bar">
            <select
              className="flex-1 min-w-32"
              aria-label="Document"
              value={id ?? ""}
              disabled={!id || !!office || busy}
              onChange={(e) => choose(e.target.value)}
            >
              {!id && <option>Documents</option>}
              {docs.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.filename}
                </option>
              ))}
            </select>
            {office ? (
              <>
                <span>
                  ONLYOFFICE ·{" "}
                  {office.mode === "edit"
                    ? "Saves to a review branch"
                    : "Read-only"}
                </span>
                <button onClick={close}>Back to review</button>
              </>
            ) : (
              <>
                {current?.download_url && (
                  <a
                    href={current.download_url}
                    download={current.document.filename}
                  >
                    Download
                  </a>
                )}
                {isWord && current && !office && (
                  <button
                    type="button"
                    aria-pressed={wordView === "pages"}
                    disabled={busy}
                    onClick={() =>
                      setWordView((view) => (view === "pages" ? "review" : "pages"))
                    }
                  >
                    <FileText />
                    {wordView === "pages" ? "Review text" : "Page view"}
                  </button>
                )}
                {id && version && session?.native_editor && (
                  <button
                    className="primary"
                    disabled={busy || (editable && locked)}
                    onClick={() =>
                      setOffice({
                        document_id: id,
                        version_id: version,
                        mode: editable ? "edit" : "view",
                      })
                    }
                  >
                    <PanelsTopLeft />
                    {editable ? "Edit in ONLYOFFICE" : "View in ONLYOFFICE"}
                  </button>
                )}
                {version && (
                  <button
                    disabled={working || readOnly}
                    onClick={() => act(exportDocument)}
                  >
                    Export {format.toUpperCase()} · review{readOnly && " (requires editor access)"}
                  </button>
                )}
              </>
            )}
          </div>
          {output && <ExportResult output={output} />}
          <div className="scroll">
            {office ? (
              <Editor session={office} close={close} />
            ) : current && isExcel ? (
              <WorkbookEditor
                review={current}
                editable={!!editable}
                locked={locked}
                pinned={!!pinned}
                jump={jump}
                apply={async (workbook: WorkbookOp) => {
                  await act(async () => {
                    const response = await api<C.RunResponse>(base + "/runs", {
                      mode: "draft_only",
                      target_document_id: id,
                      workbook,
                    });
                    setRun(response.run);
                    setTab("Activity");
                  });
                }}
              />
            ) : current && isPdf ? (
              <PdfEditor
                key={current.version.id}
                url={current.download_url}
                filename={current.document.filename}
                onSaveCopy={async (blob, name) => {
                  await upload(mid, new File([blob], name, { type: "application/pdf" }), false);
                  refresh();
                }}
              />
            ) : current && isWord && wordView === "pages" ? (
              <WordPages
                key={current.version.id}
                review={current}
                onOpenClause={(anchor) => {
                  setWordView("review");
                  requestAnimationFrame(() => {
                    const target = window.document.getElementById(anchor);
                    target?.focus({ preventScroll: true });
                    target?.scrollIntoView({ block: "start" });
                  });
                }}
              />
            ) : paper ? (
              <Paper
                review={paper}
                jump={jump}
                issue={(s) => {
                  setFocus(s);
                  setTab("Issues");
                }}
                ledger={ledger}
                key={id}
                busy={locked || !!pinned}
                resolve={canReview ? actLedger : undefined}
                onReviewFill={canReview ? reviewFill : undefined}
                onApplyInstruction={canReview ? applyInstruction : undefined}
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
        {tab !== "Document" && <aside ref={drawer} className="drawer" aria-label={tab}>
          <header className="drawer-title">
            <strong>{tab === "Citation" ? "Source preview" : tab}</strong>
            <button aria-label="Close panel" onClick={() => showPanel("Document")}><X /></button>
          </header>
          <div
            className="scroll p-5"
            key={tab + focus + (source?.span.id ?? "")}
          >
            {tab === "Citation" &&
              (source ? <Source detail={source} refresh={refresh} /> : <p>Locating evidence…</p>)}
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
                resolve={actLedger}
                busy={working || readOnly}
                focus={focus}
                mid={mid}
                targetDocId={docs.find((d) => d.role === "target_docx")?.id}
                proposals={proposals}
                openHistory={() => setTab("History")}
                refresh={refreshLedger}
              />
            )}
            {tab === "Queue" && <Queue mid={mid} jump={jump} refresh={refresh} />}
            {tab === "Approval" && (
              indexing ? <p>Wait for indexing to finish before checking approval.</p> :
              !word ? <p>Select a Word target for approval.</p> :
              pinned ? <button onClick={() => pin("")}>Review canonical checklist</button> :
              readiness && readiness.version === version ?
                <Approval data={readiness} id={id!} open={openBlocker} refresh={refresh} /> :
                <button onClick={refresh}>Status unavailable or changed. Refresh</button>
            )}
            {tab === "Source Control" && (
              <SourceControlTree
                matterId={mid}
                activeDocumentId={id ?? undefined}
                pinnedVersion={pinned}
                role={role}
                onSelectVersion={pin}
                onRefresh={refresh}
              />
            )}
            {tab === "History" &&
              (history && current && version ? (
                <ReviewHistory
                  key={version}
                  role={role}
                  author={session?.name || "Counsel"}
                  version={version}
                  history={history}
                  choose={pin}
                  refresh={refresh}
                  clauses={editable ? current.clauses : []}
                />
              ) : (
                <p>History unavailable. Refresh to retry.</p>
              ))}
            {tab === "Activity" && (
              <>
                <h2>{run?.status ?? "No runs this session"}</h2>
                {runs.length > 0 && (
                  <select
                    className="w-full"
                    value={run?.id}
                    onChange={(e) =>
                      setRun(runs.find((r) => r.id === e.target.value) ?? null)
                    }
                  >
                    {runs.map((r) => (
                      <option key={r.id} value={r.id}>
                        {new Date(r.created_at).toLocaleString()} · {r.status}
                      </option>
                    ))}
                  </select>
                )}
                {run && (
                  <>
                    {!readOnly && !active(run) && policy && (
                      <Advice key={run.id} id={run.id} />
                    )}
                    {!readOnly && active(run) && (
                      <button onClick={() => runAction("cancel")}>
                        Cancel run
                      </button>
                    )}
                    {!readOnly &&
                      ["FAILED", "CANCELLED"].includes(run.status) && (
                        <>
                          <p>Retry reuses the saved instruction and assumptions with current evidence.
                            Policy changes require a new run. A retry can incur a new charge.</p>
                          <button onClick={() => runAction("retry")}>
                            Retry with latest inputs
                          </button>
                        </>
                      )}
                    <article>
                      <a href={"/api/runs/" + run.id + "/report"} download>
                        Download run snapshot
                      </a>
                      {baseVersion && (
                        <button
                          className="link"
                          onClick={() => {
                            choose(run.target_document_id ?? "");
                            pin(baseVersion);
                          }}
                        >
                          Review input
                        </button>
                      )}
                      {typeof run.progress_json?.version_id === "string" && (
                        <button
                          className="link"
                          onClick={() => {
                            choose(run.target_document_id ?? "");
                            pin(String(run.progress_json.version_id));
                          }}
                        >
                          Review result
                        </button>
                      )}
                    </article>
                  </>
                )}
                <p>{message || run?.error_message || run?.current_phase}</p>
                <AgentEventFeed events={events} activeRun={!!active(run)} />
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
                      disabled={busy || !!office}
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
        </aside>}
      </div>
    </main>
  );
}
const mid = new URLSearchParams(location.search).get("matter");
createRoot(document.getElementById("root")!).render(
  mid ? <Workspace mid={mid} /> : <Home />,
);
