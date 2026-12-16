import { useState } from "react";
import {
  BookOpen,
  Calculator,
  CheckCircle2,
  FileSearch,
  Loader2,
  Sparkles,
  Table2,
  TriangleAlert,
  Wrench,
  XCircle,
} from "lucide-react";
import type { RunEvent, WorkflowRun } from "../../packages/contracts/ts/contracts";

type Payload = Record<string, unknown>;

type StreamCard = {
  agentBadge: string;
  target: string;
  tool?: string;
  turn?: number;
  summary: string;
  tone: "info" | "ok" | "warn" | "err" | "agent";
  icon: "reader" | "search" | "calc" | "edit" | "table" | "done" | "warn" | "err" | "info";
};

const TOOL_DESCRIPTIONS: Record<string, string> = {
  list_documents: "Indexed matter corpus",
  search_evidence: "Searched operative source spans",
  get_span: "Read full verbatim source span",
  get_clause: "Inspected target clause context",
  get_workbook_range: "Read recalculated Excel range",
  get_defined_term_usages: "Checked defined term cross-references",
  calculate: "Evaluated exact Decimal arithmetic",
  propose_clause_redline: "Proposed verified clause redline",
  fill_table_cell: "Populated empty schedule table cell",
  flag_open_item: "Flagged missing evidence for counsel",
  log_conflict: "Logged cross-document conflict",
};

function describeEvent(e: RunEvent): StreamCard {
  const p = (e.redacted_payload_json || {}) as Payload;
  const agent = typeof p.agent === "string" ? p.agent : "";
  const section = typeof p.section === "string" ? p.section : "";
  const doc = typeof p.document === "string" ? p.document : "";
  const tool = typeof p.tool === "string" ? p.tool : "";
  const phase = typeof p.phase === "string" ? p.phase : "";
  const slot = typeof p.slot === "string" ? p.slot : "";
  const turn = typeof p.turn === "number" ? p.turn : undefined;
  const status = typeof p.status === "string" ? p.status : "";

  if (e.event_type === "run.started") {
    return {
      agentBadge: "System",
      target: "Drafting run",
      summary: "Session started",
      tone: "info",
      icon: "info",
    };
  }
  if (e.event_type === "run.completed") {
    return {
      agentBadge: "System",
      target: "Publication",
      summary: "Verified Word draft published",
      tone: "ok",
      icon: "done",
    };
  }
  if (e.event_type === "run.failed") {
    return {
      agentBadge: "System",
      target: "Run failed",
      summary: String(p.error || "Drafting halted"),
      tone: "err",
      icon: "err",
    };
  }
  if (e.event_type === "edit.proposed") {
    return {
      agentBadge: "Section Agent",
      target: section || "Document",
      tool: tool || "propose_clause_redline",
      turn,
      summary: slot
        ? `Proposed verified edit for ${slot}`
        : TOOL_DESCRIPTIONS[tool] || "Proposed verified edit",
      tone: "ok",
      icon: tool === "fill_table_cell" ? "table" : "edit",
    };
  }
  if (e.event_type === "edit.committed") {
    return {
      agentBadge: "Compiler",
      target: "Word package",
      tool: tool || undefined,
      summary: tool === "flag_open_item" ? "Attached counsel open-item comment" : "Committed verified tracked change",
      tone: "ok",
      icon: "done",
    };
  }
  if (e.event_type === "edit.rejected") {
    const code = String(p.code || "REJECTED");
    return {
      agentBadge: "Gate",
      target: section || "Verification",
      tool: tool || undefined,
      turn,
      summary: `Blocked (${code}) — agent repairing`,
      tone: "warn",
      icon: "warn",
    };
  }
  if (e.event_type === "issue.logged") {
    return {
      agentBadge: agent === "reader" ? "Reader Agent" : "Section Agent",
      target: section || (typeof p.conflicts === "number" ? "Cross-document check" : "Review ledger"),
      tool: tool || undefined,
      turn,
      summary:
        typeof p.conflicts === "number"
          ? `Detected ${p.conflicts} conflicting value${p.conflicts === 1 ? "" : "s"} across sources`
          : TOOL_DESCRIPTIONS[tool] || "Flagged item for counsel review",
      tone: "warn",
      icon: "warn",
    };
  }
  if (agent === "reader") {
    if (status === "done") {
      const n = typeof p.facts_verified === "number" ? p.facts_verified : 0;
      return {
        agentBadge: "Reader Agent",
        target: doc || "Source corpus",
        summary: `Extracted ${n} citation-verified fact${n === 1 ? "" : "s"}`,
        tone: "ok",
        icon: "done",
      };
    }
    if (status === "reading") {
      return {
        agentBadge: "Reader Agent",
        target: doc || "Source document",
        summary: "Extracting operative facts and quotes",
        tone: "agent",
        icon: "reader",
      };
    }
    const docsCount = typeof p.documents === "number" ? p.documents : 0;
    return {
      agentBadge: "Reader Swarm",
      target: `${docsCount} source file${docsCount === 1 ? "" : "s"}`,
      summary: "Launched parallel document reader agents",
      tone: "agent",
      icon: "reader",
    };
  }
  if (agent === "section") {
    if (tool) {
      return {
        agentBadge: "Section Agent",
        target: section || "Clause",
        tool,
        turn,
        summary: TOOL_DESCRIPTIONS[tool] || `Executed ${tool}`,
        tone: "agent",
        icon: tool === "calculate" ? "calc" : "search",
      };
    }
    if (status === "done") {
      const actions = typeof p.actions === "number" ? p.actions : 0;
      return {
        agentBadge: "Section Agent",
        target: section || "Section",
        summary: `Completed with ${actions} verified action${actions === 1 ? "" : "s"}`,
        tone: "ok",
        icon: "done",
      };
    }
    const clauses = typeof p.clauses === "number" ? ` (${p.clauses} clauses)` : "";
    return {
      agentBadge: "Section Agent",
      target: section || "Section",
      summary: `Started autonomous drafting${clauses}`,
      tone: "agent",
      icon: "search",
    };
  }
  return {
    agentBadge: "System",
    target: e.event_type.replace(".", " "),
    summary: phase || "Updated run state",
    tone: "info",
    icon: "info",
  };
}

function EventIcon({ kind }: { kind: StreamCard["icon"] }) {
  switch (kind) {
    case "reader":
      return <BookOpen size={13} />;
    case "search":
      return <FileSearch size={13} />;
    case "calc":
      return <Calculator size={13} />;
    case "edit":
      return <Sparkles size={13} />;
    case "table":
      return <Table2 size={13} />;
    case "done":
      return <CheckCircle2 size={13} />;
    case "warn":
      return <TriangleAlert size={13} />;
    case "err":
      return <XCircle size={13} />;
    default:
      return <Wrench size={13} />;
  }
}

export function LiveRunBanner({
  run,
  events,
  onOpenActivity,
}: {
  run: WorkflowRun;
  events: RunEvent[];
  onOpenActivity: () => void;
}) {
  const latest = events[0];
  const card = latest ? describeEvent(latest) : null;
  const proposedCount = events.filter((e) => e.event_type === "edit.proposed").length;
  const docsDone = events.filter(
    (e) =>
      (e.redacted_payload_json as Payload)?.agent === "reader" &&
      (e.redacted_payload_json as Payload)?.status === "done",
  ).length;
  const sectionsDone = events.filter(
    (e) =>
      (e.redacted_payload_json as Payload)?.agent === "section" &&
      (e.redacted_payload_json as Payload)?.status === "done",
  ).length;

  return (
    <header className="live-run-banner" role="status" aria-live="polite">
      <div className="live-run-main">
        <Loader2 size={14} className="live-spin" />
        <span className="stream-agent-pill">{card ? card.agentBadge : "Agents"}</span>
        {card?.tool && <code className="stream-tool-pill">{card.tool}</code>}
        <span className="live-run-phase">
          {card
            ? `${card.target} — ${card.summary}`
            : run.current_phase || "Initializing workspace…"}
        </span>
      </div>
      <div className="live-run-stats">
        {docsDone > 0 && <span className="live-chip">{docsDone} docs</span>}
        {sectionsDone > 0 && <span className="live-chip">{sectionsDone} sections</span>}
        {proposedCount > 0 && <span className="live-chip live-chip-ok">+{proposedCount} edits</span>}
        <button className="sc-btn" onClick={onOpenActivity}>
          Stream ({events.length})
        </button>
      </div>
    </header>
  );
}

export function AgentEventFeed({
  events,
  activeRun,
}: {
  events: RunEvent[];
  activeRun: boolean;
}) {
  const [showRaw, setShowRaw] = useState<Record<number, boolean>>({});

  if (events.length === 0) {
    return (
      <p className="sc-muted">
        {activeRun ? "Waiting for agent stream events…" : "No activity events recorded yet."}
      </p>
    );
  }

  return (
    <div className="stream-list" role="log" aria-live="polite">
      {events.map((e) => {
        const card = describeEvent(e);
        const expanded = !!showRaw[e.id];
        return (
          <article key={e.id} className={`stream-item stream-${card.tone}`}>
            <div className="stream-row">
              <span className="stream-icon">
                <EventIcon kind={card.icon} />
              </span>
              <div className="stream-body">
                <div className="stream-top">
                  <div className="stream-badges">
                    <span className="stream-agent-pill">{card.agentBadge}</span>
                    <strong className="stream-target">{card.target}</strong>
                    {card.turn !== undefined && (
                      <span className="stream-turn">T{card.turn}</span>
                    )}
                  </div>
                  <small>{new Date(e.created_at).toLocaleTimeString()}</small>
                </div>
                <div className="stream-line">
                  {card.tool && <code className="stream-tool-pill">{card.tool}</code>}
                  <span className="stream-detail">{card.summary}</span>
                </div>
              </div>
            </div>
            <button
              className="stream-raw-toggle"
              onClick={() => setShowRaw((prev) => ({ ...prev, [e.id]: !prev[e.id] }))}
            >
              {expanded ? "Hide JSON" : "JSON"}
            </button>
            {expanded && (
              <pre className="stream-raw">
                {JSON.stringify(e.redacted_payload_json, null, 2)}
              </pre>
            )}
          </article>
        );
      })}
    </div>
  );
}
