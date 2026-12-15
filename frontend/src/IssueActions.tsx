import { useEffect, useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";

type Jump = (id: string, quote?: string, version?: string) => void;
type EvidenceOpt = {
  span_id: string; version_id: string | null; filename: string; value: string | null;
  quote: string; relationship: string; is_target: boolean; eligible: boolean;
};
type IssueOptions = {
  issue_id: string; fact_key: string | null; state: string; options: EvidenceOpt[];
  dependency_fingerprint: string;
  current_decision: { decision_id: string; authority: string; selected_value: string | null; reason: string; state: string } | null;
};
type ProposalCit = { span_id: string; version_id: string; filename: string; verbatim_quote: string };
type ProposalItem = {
  item_id: string; section_path: string; para_id: string; old_value: string; proposed_value: string | null;
  status: string; blocked_reasons: string[]; citations: ProposalCit[]; branch_guidance: string | null;
};
export type ProposalSet = {
  proposal_set_id: string; issue_id: string | null; status: string;
  stale: boolean; stale_reasons: string[]; items: ProposalItem[];
};
type ActionKind = "evidence" | "assumption" | "close" | "DEFERRED" | "DISMISSED";

export function IssueActions({
  issue, mid, targetDocId, savedProposal, jump, openHistory, resolve, busy,
}: {
  issue: C.LedgerIssue; mid?: string; targetDocId?: string; savedProposal?: ProposalSet;
  jump: Jump; openHistory?: () => void; resolve: (job: () => Promise<void>) => void; busy: boolean;
}) {
  const [opts, setOpts] = useState<IssueOptions>();
  const [action, setAction] = useState<ActionKind>(issue.fact_id ? "evidence" : "close");
  const [selectedSpan, setSelectedSpan] = useState("");
  const [assumptionVal, setAssumptionVal] = useState("");
  const [note, setNote] = useState("");
  const [preview, setPreview] = useState<ProposalSet | undefined>(savedProposal);
  const [err, setErr] = useState("");

  useEffect(() => { setPreview(savedProposal); }, [savedProposal]);
  useEffect(() => {
    const ctrl = new AbortController();
    api<IssueOptions>("issues/" + issue.id + "/options", undefined, ctrl.signal).then((res) => {
      setOpts(res);
      const first = res.options.find((o) => o.eligible && !o.is_target) ?? res.options.find((o) => o.eligible);
      if (first) setSelectedSpan((prev) => prev || first.span_id);
      if (!res.options.some((o) => o.eligible)) setAction((a) => (a === "evidence" ? "close" : a));
    }).catch(() => {});
    return () => ctrl.abort();
  }, [issue.id, issue.updated_at]);

  const eligible = opts?.options.filter((o) => o.eligible) ?? [];
  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    setErr("");
    resolve(async () => {
      const payload: C.ResolveIssueRequest = {
        state: action === "DEFERRED" || action === "DISMISSED" ? action : "RESOLVED",
        resolution_note: note.trim(),
        expected_decision_id: opts?.current_decision?.decision_id ?? null,
        dependency_fingerprint: opts?.dependency_fingerprint ?? null,
        ...(action === "evidence" && selectedSpan ? { evidence_span_ids: [selectedSpan] } : {}),
        ...(action === "assumption" ? { authorize_assumption: true, selected_value: assumptionVal.trim() } : {}),
      };
      await api<C.ResolveIssueResponse>("issues/" + issue.id + "/resolve", payload);
      setNote("");
    });
  };
  const requestPreview = async () => {
    if (!mid || !targetDocId) return;
    setErr("");
    try {
      setPreview(await api<ProposalSet>("matters/" + mid + "/proposals", { document_id: targetDocId, issue_id: issue.id }));
    } catch (e) { setErr(String(e)); }
  };

  return (
    <div className="space-y-2">
      {!!opts?.options.length && (
        <div>
          <small>Competing evidence ({opts.options.length})</small>
          {opts.options.map((o) => (
            <label key={o.span_id} className="block my-1">
              {action === "evidence" && o.eligible && (
                <input type="radio" name={"ev-" + issue.id} checked={selectedSpan === o.span_id} onChange={() => setSelectedSpan(o.span_id)} />
              )}{" "}
              <strong>{o.value ?? "Observed"}</strong> · {o.filename}{o.is_target ? " (draft)" : ""}{!o.eligible && " [unverified]"} — “{o.quote.slice(0, 90)}”{" "}
              <button type="button" className="link" onClick={() => jump(o.span_id, o.quote, o.version_id ?? undefined)}>Source ↗</button>
            </label>
          ))}
        </div>
      )}
      {opts?.current_decision && (
        <small className="block">
          Saved ({opts.current_decision.state} · {opts.current_decision.authority}{opts.current_decision.selected_value ? ": " + opts.current_decision.selected_value : ""}): {opts.current_decision.reason}
        </small>
      )}
      <form className="space-y-2" onSubmit={submit}>
        <select aria-label="Decision action" value={action} onChange={(e) => setAction(e.target.value as ActionKind)}>
          {!!eligible.length && <option value="evidence">Select evidence source</option>}
          {issue.fact_id && <option value="assumption">Authorize explicit assumption</option>}
          <option value="close">Close ticket only (no document edit)</option>
          <option value="DEFERRED">Defer (no document edit)</option>
          <option value="DISMISSED">Dismiss (no document edit)</option>
        </select>
        {action === "assumption" && (
          <input className="w-full" required aria-label="Assumed value" placeholder="Explicitly authorized value"
            value={assumptionVal} onChange={(e) => setAssumptionVal(e.target.value)} />
        )}
        <textarea className="w-full" required aria-label="Resolution note" placeholder="Reason for decision"
          value={note} onChange={(e) => setNote(e.target.value)} />
        <header>
          <button disabled={busy || (action === "evidence" && !selectedSpan)}>Save decision</button>
          {mid && targetDocId && <button type="button" disabled={busy} onClick={requestPreview}>Preview impacted redraft</button>}
        </header>
      </form>
      {err && <p role="alert">{err}</p>}
      {preview && (
        <div className="space-y-1">
          <small>
            Proposal {preview.proposal_set_id.slice(0, 8)} · {preview.items.length} item(s)
            {preview.stale && " · STALE (" + preview.stale_reasons.join(", ") + ")"}
          </small>
          {!preview.items.length && <small className="block">No targeted clause changes proposed.</small>}
          {preview.items.map((it) => (
            <blockquote key={it.item_id} className="space-y-1">
              <small>{it.section_path || it.para_id} · {it.status.replace("_", " ")}</small>
              <p><del>{it.old_value}</del> → <ins>{it.proposed_value ?? "Blocked"}</ins></p>
              {it.citations.map((c, n) => (
                <button type="button" className="link" key={c.span_id + n}
                  onClick={() => jump(c.span_id, c.verbatim_quote, c.version_id)}>
                  {c.filename}: “{c.verbatim_quote.slice(0, 60)}” ↗
                </button>
              ))}
              {!!it.blocked_reasons.length && <small className="warning block">Blocked: {it.blocked_reasons.join(", ")}</small>}
              {it.status === "branch_review" && (
                <p>
                  {it.branch_guidance}{" "}
                  {openHistory && <button type="button" className="link" onClick={openHistory}>Open branch review →</button>}
                </p>
              )}
            </blockquote>
          ))}
        </div>
      )}
    </div>
  );
}
