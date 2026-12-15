import { useEffect, useId, useState } from "react";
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

  const rawEligible = opts?.options.filter((o) => o.eligible) ?? [];
  // Deduplicate identical (value, filename, eligible) options so repeated mentions do not clutter choices
  const dedupedOptions = (() => {
    if (!opts?.options.length) return [];
    const grouped = new Map<string, EvidenceOpt & { count: number }>();
    for (const o of opts.options) {
      const normVal = (o.value ?? "Observed").trim().toLowerCase();
      const key = `${normVal}|${o.filename.toLowerCase()}|${o.eligible ? "1" : "0"}`;
      const existing = grouped.get(key);
      if (existing) {
        existing.count += 1;
      } else {
        grouped.set(key, { ...o, count: 1 });
      }
    }
    return Array.from(grouped.values());
  })();
  const eligible = dedupedOptions.filter((o) => o.eligible);
  const selectedOpt =
    eligible.find((o) => o.span_id === choice) ??
    rawEligible.find((o) => o.span_id === choice);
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
          {!!dedupedOptions.length && (
            <div className="inline-options" role="radiogroup" aria-label="Options found in data room">
              <span className="inline-section-label">Options found in data room</span>
              {dedupedOptions.map((o) => (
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
                    {o.count > 1 ? ` · ${o.count} mentions` : ""}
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
const MATERIAL_SLOT_RE =
  /_|^\[(?:insert|specify|list|name|date|execution date|days|price|amount|company name|state|jurisdiction|number|monthly)\b/i;

export type BlankField = {
  id: string;
  raw: string;
  label: string;
  context: string;
};

function trimStartWord(s: string): string {
  const cleaned = s.replace(/\s+/g, " ").trimStart();
  if (cleaned.length <= 26) return cleaned;
  const tail = cleaned.slice(-26);
  const space = tail.indexOf(" ");
  return space > 0 && space < 14 ? tail.slice(space + 1) : tail;
}

function trimEndWord(s: string): string {
  const cleaned = s.replace(/\s+/g, " ").trimEnd();
  if (cleaned.length <= 32) return cleaned;
  const head = cleaned.slice(0, 32);
  const space = head.lastIndexOf(" ");
  return space > 12 ? head.slice(0, space) : head;
}

export function extractUnfilledBlanks(clauseText: string): BlankField[] {
  const blanks: BlankField[] = [];
  SLOT_RE.lastIndex = 0;
  let m: RegExpExecArray | null;
  let idx = 0;
  while ((m = SLOT_RE.exec(clauseText)) !== null) {
    const raw = m[0];
    if (!MATERIAL_SLOT_RE.test(raw)) continue;
    const before = trimStartWord(clauseText.slice(Math.max(0, m.index - 36), m.index));
    const after = trimEndWord(
      clauseText.slice(m.index + raw.length, m.index + raw.length + 44),
    );
    const shortSlot = raw.includes("_") ? "[___]" : raw;
    const context = `${before}${raw}${after}`.replace(/\s+/g, " ").trim();
    const label = `${before}${shortSlot}${after}`.replace(/\s+/g, " ").trim();
    blanks.push({
      id: `blank-${idx++}`,
      raw,
      label,
      context,
    });
  }
  return blanks;
}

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
  const blanks = extractUnfilledBlanks(clauseText);
  const uid = useId();
  const [values, setValues] = useState<Record<string, string>>({});
  const [submitted, setSubmitted] = useState<Record<string, boolean>>({});
  const [generalValue, setGeneralValue] = useState("");

  const scope = title ? `${sectionLabel} (${title})` : sectionLabel;

  const applyBlank = (blank: BlankField) => {
    const trimmed = (values[blank.id] ?? "").trim();
    if (!trimmed) return;
    const instruction = `For ${scope}, fill ${blank.label} with "${trimmed}"`;
    const assumptions =
      uniqueSlot && blank.raw === uniqueSlot ? { [uniqueSlot]: trimmed } : undefined;
    onApplyInstruction(instruction, assumptions);
    setSubmitted((prev) => ({ ...prev, [blank.id]: true }));
    setValues((prev) => ({ ...prev, [blank.id]: "" }));
  };

  const filledBlanks = blanks.filter((b) => (values[b.id] ?? "").trim().length > 0);

  const applyAllFilled = () => {
    if (!filledBlanks.length) return;
    const parts = filledBlanks.map(
      (b) => `${b.label} = "${(values[b.id] ?? "").trim()}"`,
    );
    const instruction = `For ${scope}, fill: ${parts.join("; ")}`;
    const assumptions =
      filledBlanks.length === 1 && uniqueSlot && filledBlanks[0].raw === uniqueSlot
        ? { [uniqueSlot]: (values[filledBlanks[0].id] ?? "").trim() }
        : undefined;
    onApplyInstruction(instruction, assumptions);
    const nextSubmitted = { ...submitted };
    const nextValues = { ...values };
    for (const b of filledBlanks) {
      nextSubmitted[b.id] = true;
      nextValues[b.id] = "";
    }
    setSubmitted(nextSubmitted);
    setValues(nextValues);
  };

  if (blanks.length > 0) {
    return (
      <div
        className="inline-custom-block"
        onClick={(e) => e.stopPropagation()}
      >
        <span className="inline-section-label">
          Fill unfilled blank{blanks.length > 1 ? `s (${blanks.length})` : ""}
        </span>
        <div className="inline-blanks-list">
          {blanks.map((b, i) => {
            const val = values[b.id] ?? "";
            return (
              <form
                key={b.id}
                className="inline-blank-row"
                onSubmit={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                  applyBlank(b);
                }}
              >
                <label className="inline-blank-label" htmlFor={`${uid}-${b.id}`}>
                  {blanks.length > 1 ? `${i + 1}. ` : ""}
                  {b.label}
                  {submitted[b.id] && <span className="inline-sent-tag">Sent</span>}
                </label>
                <div className="inline-blank-controls">
                  <input
                    id={`${uid}-${b.id}`}
                    type="text"
                    className="inline-input"
                    aria-label={`Fill blank ${i + 1}: ${b.label}`}
                    placeholder="Enter value…"
                    disabled={busy}
                    value={val}
                    onChange={(e) =>
                      setValues((prev) => ({ ...prev, [b.id]: e.target.value }))
                    }
                  />
                  <button
                    type="submit"
                    className="inline-btn-secondary inline-blank-apply"
                    disabled={busy || !val.trim()}
                  >
                    Apply
                  </button>
                </div>
              </form>
            );
          })}
        </div>
        {filledBlanks.length > 1 && (
          <div className="inline-actions-row">
            <button
              type="button"
              className="primary inline-submit"
              disabled={busy}
              onClick={applyAllFilled}
            >
              Apply all filled ({filledBlanks.length})
            </button>
          </div>
        )}
      </div>
    );
  }

  const submitGeneral = (e: React.FormEvent) => {
    e.preventDefault();
    e.stopPropagation();
    const trimmed = generalValue.trim();
    if (!trimmed) return;
    const instruction = `For ${scope}: ${trimmed}`;
    const assumptions = uniqueSlot ? { [uniqueSlot]: trimmed } : undefined;
    onApplyInstruction(instruction, assumptions);
    setGeneralValue("");
  };

  return (
    <form
      className="inline-custom-block"
      onSubmit={submitGeneral}
      onClick={(e) => e.stopPropagation()}
    >
      <label className="inline-section-label">
        Custom information for this clause
        <textarea
          rows={2}
          className="inline-input inline-textarea"
          aria-label={`Custom information for ${title || sectionLabel}`}
          placeholder="Enter custom info or drafting instruction…"
          disabled={busy}
          value={generalValue}
          onChange={(e) => setGeneralValue(e.target.value)}
        />
      </label>
      <div className="inline-actions-row">
        <button
          type="submit"
          className="inline-btn-secondary"
          disabled={busy || !generalValue.trim()}
        >
          Apply to draft
        </button>
      </div>
    </form>
  );
}
