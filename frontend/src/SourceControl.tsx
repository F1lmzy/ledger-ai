import { useCallback, useEffect, useState } from "react";
import {
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Download,
  GitBranch,
  GitCommitHorizontal,
  GitMerge,
  RotateCcw,
  TriangleAlert,
} from "lucide-react";
import { api } from "./api";

export type EditSummary = {
  paragraph?: number | null;
  original: string;
  replacement: string;
  disposition: string;
  citations: number;
};

export type ConflictSummary = {
  code: string;
  expected: string;
  proposed: string;
};

export type CommitNode = {
  id: string;
  document_id: string;
  version_num: number;
  parent_id: string | null;
  branch_base_id: string | null;
  is_head: boolean;
  is_merge: boolean;
  conflict_free_merge: boolean;
  kind: string;
  origin: string;
  decision?: string | null;
  model: string;
  workflow_id: string;
  instruction: string;
  reader_agents: number;
  section_agents: number;
  edits_count: number;
  conflicts_count: number;
  rebase?: {
    rebased: number;
    merged_identical: number;
    conflicts: number;
  } | null;
  restored_from_version_id?: string | null;
  edit_summaries: EditSummary[];
  conflict_summaries: ConflictSummary[];
  blob_sha256: string;
  created_at: string;
};

export type DocumentTree = {
  document_id: string;
  filename: string;
  role: string;
  head_version_id: string;
  commits: CommitNode[];
  summary: {
    total_commits: number;
    merge_commits: number;
    conflict_free_merges: number;
    conflicts_total: number;
  };
};

export type WorkspaceSourceControl = {
  matter_id: string;
  documents: DocumentTree[];
  summary: {
    documents: number;
    total_commits: number;
    merge_commits: number;
    conflict_free_merges: number;
    conflicts_total: number;
  };
};

function nodeColor(c: CommitNode): string {
  if (c.is_merge) {
    return c.conflict_free_merge ? "#059669" : "#d97706";
  }
  if (c.origin === "upload") return "#64748b";
  if (c.origin === "restore" || c.origin === "counsel" || c.origin === "onlyoffice") {
    return "#7c3aed";
  }
  return "#2563eb";
}

function originLabel(c: CommitNode): string {
  if (c.is_merge) return c.conflict_free_merge ? "Clean merge" : "Merged with conflicts";
  if (c.origin === "upload") return "Initial upload";
  if (c.origin === "restore") return "Restored";
  if (c.origin === "onlyoffice") return "Native editor";
  if (c.origin === "counsel") return "Counsel edit";
  return "Agent commit";
}

export function SourceControlTree({
  matterId,
  activeDocumentId,
  pinnedVersion,
  role,
  onSelectVersion,
  onRefresh,
}: {
  matterId: string;
  activeDocumentId?: string;
  pinnedVersion?: string;
  role?: string;
  onSelectVersion: (versionId: string) => void;
  onRefresh: () => void;
}) {
  const [data, setData] = useState<WorkspaceSourceControl | null>(null);
  const [selectedDocId, setSelectedDocId] = useState<string>(activeDocumentId || "");
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const readOnly = role === "viewer";

  const load = useCallback(() => {
    setError("");
    api<WorkspaceSourceControl>(`matters/${matterId}/source-control`)
      .then((res) => {
        setData(res);
        setSelectedDocId((prev) => {
          if (prev && res.documents.some((d) => d.document_id === prev)) return prev;
          if (activeDocumentId && res.documents.some((d) => d.document_id === activeDocumentId)) {
            return activeDocumentId;
          }
          return res.documents[0]?.document_id || "";
        });
      })
      .catch((e) => setError(String(e)));
  }, [matterId, activeDocumentId]);

  useEffect(() => {
    load();
  }, [load]);

  async function restore(docId: string, commit: CommitNode) {
    setBusy(true);
    setError("");
    try {
      await api(`documents/${docId}/checkout`, {
        version_id: commit.id,
        reason: `Restored v${commit.version_num} from Source Control`,
      });
      onSelectVersion("");
      load();
      onRefresh();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }

  if (!data && !error) {
    return <p className="sc-muted">Loading workspace source control tree…</p>;
  }

  const tree = data?.documents.find((d) => d.document_id === selectedDocId) || data?.documents[0];
  const commitsDesc = tree ? [...tree.commits].reverse() : [];
  const versionById = new Map<string, number>(
    (tree?.commits || []).map((c) => [c.id, c.version_num]),
  );

  // Track which rows sit inside an active simultaneous branch span for the SVG rail.
  const branchSpans: { topIdx: number; bottomIdx: number; clean: boolean }[] = [];
  commitsDesc.forEach((c, idx) => {
    if (c.is_merge && c.branch_base_id) {
      const baseIdx = commitsDesc.findIndex((x) => x.id === c.branch_base_id);
      if (baseIdx > idx) {
        branchSpans.push({ topIdx: idx, bottomIdx: baseIdx, clean: c.conflict_free_merge });
      }
    }
  });

  return (
    <div className="sc-root">
      <div className="sc-header">
        <div>
          <h2 className="sc-title">
            <GitBranch size={16} /> Workspace source control
          </h2>
          {data && (
            <div className="sc-stats">
              <span className="sc-pill">{data.summary.total_commits} commits</span>
              <span className="sc-pill sc-pill-clean">
                <GitMerge size={12} /> {data.summary.conflict_free_merges} clean merges
              </span>
              {data.summary.conflicts_total > 0 && (
                <span className="sc-pill sc-pill-warn">
                  <TriangleAlert size={12} /> {data.summary.conflicts_total} conflicts
                </span>
              )}
            </div>
          )}
        </div>
        <button className="sc-btn" onClick={load} disabled={busy}>
          Refresh
        </button>
      </div>

      {error && (
        <p role="alert" className="sc-error">
          {error}
        </p>
      )}

      {data && data.documents.length > 1 && (
        <label className="sc-doc-picker">
          <span>Document</span>
          <select
            value={selectedDocId}
            onChange={(e) => setSelectedDocId(e.target.value)}
          >
            {data.documents.map((d) => (
              <option key={d.document_id} value={d.document_id}>
                {d.filename} ({d.summary.total_commits}v
                {d.summary.conflict_free_merges > 0
                  ? ` · ${d.summary.conflict_free_merges} clean merge${d.summary.conflict_free_merges > 1 ? "s" : ""}`
                  : ""}
                )
              </option>
            ))}
          </select>
        </label>
      )}

      {tree && (
        <div className="sc-tree" role="list" aria-label="Commit graph">
          {commitsDesc.map((c, idx) => {
            const isFirst = idx === 0;
            const isLast = idx === commitsDesc.length - 1;
            const isExpanded = !!expanded[c.id];
            const isSelected =
              pinnedVersion ? pinnedVersion === c.id : c.is_head;
            const color = nodeColor(c);
            const activeSpan = branchSpans.find((s) => idx >= s.topIdx && idx <= s.bottomIdx);
            const mergeStartsHere = branchSpans.find((s) => s.topIdx === idx);
            const branchForksHere = branchSpans.find((s) => s.bottomIdx === idx);
            const branchLineColor = activeSpan?.clean ? "#10b981" : "#f59e0b";
            const baseVersionNum = c.branch_base_id
              ? versionById.get(c.branch_base_id)
              : undefined;
            const parentVersionNum = c.parent_id
              ? versionById.get(c.parent_id)
              : undefined;

            return (
              <div
                key={c.id}
                role="listitem"
                className={`sc-row ${isSelected ? "sc-row-active" : ""}`}
              >
                <div className="sc-rail" aria-hidden="true">
                  <svg viewBox="0 0 48 80" preserveAspectRatio="none" className="sc-svg">
                    {/* Main vertical trunk */}
                    {!isFirst && (
                      <line x1="16" y1="0" x2="16" y2="24" stroke="#cbd5e1" strokeWidth="2.5" />
                    )}
                    {!isLast && (
                      <line x1="16" y1="24" x2="16" y2="80" stroke="#cbd5e1" strokeWidth="2.5" />
                    )}

                    {/* Simultaneous agent branch lane */}
                    {activeSpan && !mergeStartsHere && !branchForksHere && (
                      <line
                        x1="36"
                        y1="0"
                        x2="36"
                        y2="80"
                        stroke={branchLineColor}
                        strokeWidth="2.2"
                        strokeDasharray="4 2"
                      />
                    )}
                    {mergeStartsHere && (
                      <path
                        d="M 16 24 C 30 24, 36 32, 36 80"
                        fill="none"
                        stroke={branchLineColor}
                        strokeWidth="2.2"
                      />
                    )}
                    {branchForksHere && (
                      <path
                        d="M 36 0 C 36 16, 28 24, 16 24"
                        fill="none"
                        stroke={branchLineColor}
                        strokeWidth="2.2"
                      />
                    )}

                    {/* Commit node */}
                    <circle
                      cx="16"
                      cy="24"
                      r={c.is_merge || c.is_head ? 7 : 5.5}
                      fill={color}
                      stroke="#ffffff"
                      strokeWidth="2"
                    />
                    {c.is_merge && (
                      <circle cx="16" cy="24" r="2.5" fill="#ffffff" />
                    )}
                  </svg>
                </div>

                <article className="sc-card">
                  <div className="sc-card-top">
                    <div className="sc-card-badges">
                      <strong className="sc-ver">v{c.version_num}</strong>
                      {c.is_head && <span className="sc-tag sc-tag-head">HEAD</span>}
                      <span
                        className={`sc-tag ${
                          c.is_merge
                            ? c.conflict_free_merge
                              ? "sc-tag-clean"
                              : "sc-tag-warn"
                            : "sc-tag-origin"
                        }`}
                      >
                        {c.is_merge ? (
                          c.conflict_free_merge ? (
                            <CheckCircle2 size={11} />
                          ) : (
                            <TriangleAlert size={11} />
                          )
                        ) : (
                          <GitCommitHorizontal size={11} />
                        )}{" "}
                        {originLabel(c)}
                      </span>
                      <code className="sc-sha">{c.blob_sha256}</code>
                    </div>
                    <small className="sc-time">
                      {new Date(c.created_at).toLocaleTimeString([], {
                        hour: "2-digit",
                        minute: "2-digit",
                      })}
                    </small>
                  </div>

                  {c.is_merge && c.rebase && (
                    <p
                      className={`sc-merge-note ${
                        c.conflict_free_merge ? "sc-merge-clean" : "sc-merge-warn"
                      }`}
                    >
                      {c.conflict_free_merge
                        ? `Merged branch from v${baseVersionNum ?? "?"} onto v${parentVersionNum ?? "?"} cleanly (${c.rebase.rebased} rebased, ${c.rebase.merged_identical} identical, 0 conflicts).`
                        : `Merged branch from v${baseVersionNum ?? "?"} onto v${parentVersionNum ?? "?"} (${c.rebase.rebased} rebased, ${c.rebase.conflicts} conflict${c.rebase.conflicts > 1 ? "s" : ""}).`}
                    </p>
                  )}

                  {c.instruction && <p className="sc-msg">{c.instruction}</p>}

                  <div className="sc-meta">
                    {c.model && <span>{c.model}</span>}
                    {c.reader_agents > 0 && <span>{c.reader_agents} readers</span>}
                    {c.section_agents > 0 && <span>{c.section_agents} sections</span>}
                    {c.edits_count > 0 && <span>+{c.edits_count} edits</span>}
                  </div>

                  <div className="sc-actions">
                    {(c.edit_summaries.length > 0 || c.conflict_summaries.length > 0) && (
                      <button
                        className="sc-btn"
                        onClick={() =>
                          setExpanded((prev) => ({ ...prev, [c.id]: !prev[c.id] }))
                        }
                      >
                        {isExpanded ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
                        {isExpanded ? "Hide edits" : `View edits (${c.edit_summaries.length})`}
                      </button>
                    )}
                    {tree.document_id === activeDocumentId && (
                      <button
                        className="sc-btn"
                        aria-pressed={isSelected}
                        onClick={() => onSelectVersion(c.is_head ? "" : c.id)}
                      >
                        {isSelected ? "Viewing" : "Inspect"}
                      </button>
                    )}
                    <a className="sc-btn" href={`/api/download/${c.id}`} download>
                      <Download size={12} /> Download
                    </a>
                    {!readOnly && !c.is_head && (
                      <button
                        className="sc-btn"
                        disabled={busy}
                        onClick={() => restore(tree.document_id, c)}
                      >
                        <RotateCcw size={12} /> Restore
                      </button>
                    )}
                  </div>

                  {isExpanded && (
                    <div className="sc-diffs">
                      {c.edit_summaries.map((e, i) => (
                        <div key={i} className="sc-diff-item">
                          <span className="sc-diff-para">
                            {e.paragraph ? `¶${e.paragraph}` : "Cell"}
                          </span>
                          <span className="sc-diff-del">{e.original || "(empty)"}</span>
                          <span className="sc-diff-arrow">→</span>
                          <span className="sc-diff-ins">{e.replacement}</span>
                          {e.citations > 0 && (
                            <small className="sc-diff-cite">{e.citations} cite</small>
                          )}
                        </div>
                      ))}
                      {c.conflict_summaries.map((cf, i) => (
                        <div key={`c-${i}`} className="sc-diff-conflict">
                          <strong>{cf.code}</strong>: {cf.expected} → {cf.proposed}
                        </div>
                      ))}
                    </div>
                  )}
                </article>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
