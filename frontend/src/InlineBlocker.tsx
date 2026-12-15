import { useEffect, useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";

type Jump = (id: string, quote?: string, version?: string) => void;
type Resolve = (job: () => Promise<void>) => void;

type EvidenceOpt = {
  span_id: string;
  version_id: string | null;
  filename: string;
  value: string | null;
  quote: string;
  relationship: string;
  is_target: boolean;
  eligible: boolean;
};

type IssueOptions = {
  issue_id: string;
  fact_key: string | null;
  state: string;
  options: EvidenceOpt[];
  dependency_fingerprint: string;
  current_decision: {
    decision_id: string;
    authority: string;
    selected_value: string | null;
    reason: string;
    state: string;
  } | null;
};

const UUID_RE = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi;

function cleanDescription(text: string): string {
  return text
    .replace(/\s*\[[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\]/gi, "")
    .replace(UUID_RE, "")
    .replace(/[ \t]{2,}/g, " ")
    .trim();
}

function labelForIssueType(issueType: string): string {
  const map: Record<string, string> = {
    CROSS_DOCUMENT_CONFLICT: "Data-room conflict",
    PROTECTED_REVISION: "Protected counsel edit",
    ROW_RECONCILIATION_MISMATCH: "Cap-table mismatch",
    EXECUTION_DEFECT: "Execution gap",
    OPEN_ITEM: "Open item",
    SOURCE_MISSING: "Missing source",
    CASCADE_WARNING: "Cascade warning",
  };
  return map[issueType] ?? issueType.replaceAll("_", " ").toLowerCase();
}

export function InlineIssueBox({
  issue,
  issueLabel,
  jump,
  resolve,
  busy,
  onOpenIssue,
}: {
  issue: C.LedgerIssue;
  issueLabel?: string;
  jump: Jump;
  resolve?: Resolve;
  busy?: boolean;
  onOpenIssue: (id: string) => void;
}) {
  const [opts, setOpts] = useState<IssueOptions>();
  const [loading, setLoading] = useState(false);
  const [choice, setChoice] = useState<string>(""); // span_id or "__custom__"
  const [customVal, setCustomVal] = useState("");
  const [note, setNote] = useState("");
  const [savedMsg, setSavedMsg] = useState("");
  const [err, setErr] = useState("");

  const isReading = typeof issue.resolution_json?.reading === "string";
  const shouldLoadOptions = !isReading && (!!issue.fact_id || issue.issue_type === "CROSS_DOCUMENT_CONFLICT");

  useEffect(() => {
    if (!shouldLoadOptions) return;
    const ctrl = new AbortController();
    setLoading(true);
    api<IssueOptions>("issues/" + issue.id + "/options", undefined, ctrl.signal)
      .then((res) => {
        if (ctrl.signal.aborted) return;
        setOpts(res);
        const firstEligible =
          res.options.find((o) => o.eligible && !o.is_target) ??
          res.options.find((o) => o.eligible);
        if (firstEligible) {
          setChoice((prev) => prev || firstEligible.span_id);
        } else if (issue.fact_id) {
          setChoice((prev) => prev || "__custom__");
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [issue.id, issue.updated_at, issue.fact_id, shouldLoadOptions]);

  const eligible = opts?.options.filter((o) => o.eligible) ?? [];
  const selectedOpt = eligible.find((o) => o.span_id === choice);
  const isCustom = choice === "__custom__";

  const handleResolve = (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    if (!resolve) return;
    setErr("");
    setSavedMsg("");
    if (isCustom && !customVal.trim()) {
      setErr("Enter a custom value first.");
      return;
    }
    if (!isCustom && !selectedOpt) {
      setErr("Pick one of the options or enter a custom value.");
      return;
    }
    const defaultNote = isCustom
      ? `Counsel-entered value: ${customVal.trim()}`
      : `Selected ${selectedOpt?.value ?? "option"} from ${selectedOpt?.filename ?? "source"}`;
    const payload: C.ResolveIssueRequest = {
      state: "RESOLVED",
      resolution_note: note.trim() || defaultNote,
      expected_decision_id: opts?.current_decision?.decision_id ?? null,
      dependency_fingerprint: opts?.dependency_fingerprint ?? null,
      ...(isCustom
        ? { authorize_assumption: true, selected_value: customVal.trim() }
        : { evidence_span_ids: [selectedOpt!.span_id] }),
    };
    resolve(async () => {
      await api<C.ResolveIssueResponse>("issues/" + issue.id + "/resolve", payload);
      setNote("");
      setCustomVal("");
      setSavedMsg("Decision saved.");
    });
  };

  return (
    <div
      className="inline-blocker"
      onClick={(e) => e.stopPropagation()}
      data-issue-id={issue.id}
    >
      <div className="inline-blocker-head">
        <span className={issue.severity === "BLOCKING" ? "inline-sev sev-blocking" : "inline-sev"}>
          {issue.severity === "BLOCKING" ? "Blocker" : labelForIssueType(issue.issue_type)}
        </span>
        <span className="inline-blocker-kind">{labelForIssueType(issue.issue_type)}</span>
      </div>
      <p className="inline-blocker-desc">{cleanDescription(issue.description)}</p>

      {isReading && (
        <button
          type="button"
          className="inline-btn-secondary"
          onClick={() =>
            jump(
              String(issue.resolution_json.reading),
              undefined,
              String(issue.resolution_json.version ?? ""),
            )
          }
        >
          Inspect OCR crop ↗
        </button>
      )}

      {!isReading && loading && <small className="inline-muted">Loading options…</small>}

      {!isReading && !loading && (eligible.length > 0 || !!issue.fact_id) && resolve && (
        <form className="inline-blocker-form" onSubmit={handleResolve}>
          {!!opts?.options.length && (
            <div className="inline-options" role="radiogroup" aria-label="Options found in data room">
              <span className="inline-section-label">Options found in data room</span>
              {opts.options.map((o) => (
                <label
                  key={o.span_id}
                  className={`inline-option ${choice === o.span_id ? "inline-option-active" : ""} ${!o.eligible ? "inline-option-disabled" : ""}`}
                >
                  <div className="inline-option-top">
                    <input
                      type="radio"
                      name={`inline-opt-${issue.id}`}
                      disabled={!o.eligible || busy}
                      checked={choice === o.span_id}
                      onChange={() => setChoice(o.span_id)}
                    />
                    <strong className="inline-option-val">{o.value ?? "Observed"}</strong>
                    <button
                      type="button"
                      className="inline-src-link"
                      onClick={(e) => {
                        e.preventDefault();
                        e.stopPropagation();
                        jump(o.span_id, o.quote, o.version_id ?? undefined);
                      }}
                    >
                      Source ↗
                    </button>
                  </div>
                  <span className="inline-option-meta">
                    {o.filename}
                    {o.is_target ? " (draft)" : ""}
                    {!o.eligible ? " · unverified OCR" : ""}
                  </span>
                  {o.quote && (
                    <span className="inline-option-quote">“{o.quote.slice(0, 95)}”</span>
                  )}
                </label>
              ))}
            </div>
          )}

          {!!issue.fact_id && (
            <div
              className={`inline-option inline-option-custom ${isCustom ? "inline-option-active" : ""}`}
            >
              <label className="inline-option-top">
                <input
                  type="radio"
                  name={`inline-opt-${issue.id}`}
                  disabled={busy}
                  checked={isCustom}
                  onChange={() => setChoice("__custom__")}
                />
                <strong className="inline-option-val">Enter custom value</strong>
              </label>
              {isCustom && (
                <input
                  type="text"
                  className="inline-input"
                  aria-label="Custom value"
                  placeholder="Type authorized value…"
                  disabled={busy}
                  value={customVal}
                  onChange={(e) => setCustomVal(e.target.value)}
                />
              )}
            </div>
          )}

          <input
            type="text"
            className="inline-input inline-note"
            aria-label="Decision note"
            placeholder="Optional note for audit trail"
            disabled={busy}
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />

          <div className="inline-actions-row">
            <button
              type="submit"
              className="primary inline-submit"
              disabled={busy || (isCustom ? !customVal.trim() : !selectedOpt)}
            >
              {isCustom ? "Save custom value" : "Use selected option"}
            </button>
            <button
              type="button"
              className="link inline-details-link"
              onClick={() => onOpenIssue(issue.id)}
            >
              {issueLabel ?? "More options →"}
            </button>
          </div>
          {err && <p className="inline-err" role="alert">{err}</p>}
          {savedMsg && <p className="inline-ok" role="status">{savedMsg}</p>}
        </form>
      )}

      {!isReading && !loading && !eligible.length && !issue.fact_id && (
        <button
          type="button"
          className="link inline-details-link"
          onClick={() => onOpenIssue(issue.id)}
        >
          {issueLabel ?? "Open in Issues tab →"}
        </button>
      )}
    </div>
  );
}

const SLOT_RE = /\[[^\[\]\n]{0,160}\]/g;

export function InlineCustomInfo({
  sectionLabel,
  title,
  clauseText,
  uniqueSlot,
  busy,
  onApplyInstruction,
}: {
  sectionLabel: string;
  title?: string;
  clauseText: string;
  uniqueSlot?: string;
  busy?: boolean;
  onApplyInstruction: (instruction: string, assumptions?: Record<string, string>) => void;
}) {
  const [value, setValue] = useState("");
  const slots = Array.from(new Set(clauseText.match(SLOT_RE) ?? [])).slice(0, 3);
  const hint =
    slots.length > 0
      ? `Enter value for ${slots.join(", ")}…`
      : "Enter custom info or drafting instruction…";

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const trimmed = value.trim();
    if (!trimmed) return;
    const scope = title ? `${sectionLabel} (${title})` : sectionLabel;
    const instruction = `For ${scope}: ${trimmed}`;
    const assumptions = uniqueSlot ? { [uniqueSlot]: trimmed } : undefined;
    onApplyInstruction(instruction, assumptions);
    setValue("");
  };

  return (
    <form
      className="inline-custom-block"
      onSubmit={submit}
      onClick={(e) => e.stopPropagation()}
    >
      <label className="inline-section-label">
        Custom information for this clause
        <textarea
          rows={2}
          className="inline-input inline-textarea"
          aria-label={`Custom information for ${title || sectionLabel}`}
          placeholder={hint}
          disabled={busy}
          value={value}
          onChange={(e) => setValue(e.target.value)}
        />
      </label>
      <div className="inline-actions-row">
        <button
          type="submit"
          className="inline-btn-secondary"
          disabled={busy || !value.trim()}
        >
          Apply to draft
        </button>
      </div>
    </form>
  );
}
