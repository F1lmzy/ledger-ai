import { useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";

type Jump = (id: string) => void;
export function Facts({
  ledger,
  jump,
}: {
  ledger: C.MatterLedgerResponse;
  jump: Jump;
}) {
  return (
    <>
      {!ledger.facts.length && <p>Run an audit to collect facts.</p>}
      {ledger.facts.map((f) => (
        <article key={f.id}>
          <header>
            <strong>{f.fact_key.replaceAll("_", " ")}</strong>
            <small className={f.status === "verified" ? "good" : ""}>
              {f.status.replaceAll("_", " ")}
            </small>
          </header>
          <h2>
            {f.display_value ?? JSON.stringify(f.normalized_value) ?? "—"}{" "}
            {f.unit}
          </h2>
          {ledger.evidence_links
            .filter((l) => l.fact_id === f.id)
            .map((l, i) => (
              <button className="link" key={i} onClick={() => jump(l.span_id)}>
                {l.relationship.replaceAll("_", " ")} [{i + 1}] ↗
              </button>
            ))}
        </article>
      ))}
      {ledger.family_deltas.map((t) => (
        <article key={t.family_id}>
          <strong>{t.template_label}</strong>
          <details>
            <summary>Compare {t.rows.length} documents</summary>
            {t.rows.map((row) => (
              <div className="my-3" key={row.document_id}>
                <b>{row.filename}</b>
                {Object.entries(row.fields).map(([key, value]) => (
                  <p
                    className={
                      row.differs_from_baseline.includes(key) ? "warning" : ""
                    }
                    key={key}
                  >
                    {key}: {JSON.stringify(value)}
                  </p>
                ))}
              </div>
            ))}
          </details>
        </article>
      ))}
    </>
  );
}

type Resolve = (job: () => Promise<void>) => void;
function Decision({
  issue: i,
  resolve,
  busy,
}: {
  issue: C.LedgerIssue;
  resolve: Resolve;
  busy: boolean;
}) {
  return (
    <form
      className="space-y-2"
      onSubmit={(e) => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        resolve(async () => {
          await api<C.ResolveIssueResponse>("issues/" + i.id + "/resolve", {
            state: data.get("state"),
            selected_value: data.get("value") || undefined,
            resolution_note: String(data.get("note")).trim(),
          });
        });
      }}
    >
      {i.fact_id && (
        <input
          className="w-full"
          name="value"
          aria-label="Selected value"
          placeholder="Selected value (optional)"
        />
      )}
      <textarea
        className="w-full"
        required
        name="note"
        aria-label="Resolution note"
        placeholder="Resolution note"
      />
      <header>
        <select aria-label="Decision" name="state">
          <option value="RESOLVED">Resolve</option>
          <option value="DEFERRED">Defer</option>
          <option value="DISMISSED">Dismiss</option>
        </select>
        <button disabled={busy}>Save decision</button>
      </header>
    </form>
  );
}

export function Issues({
  ledger,
  jump,
  resolve,
  busy,
  focus,
}: {
  ledger: C.MatterLedgerResponse;
  jump: Jump;
  resolve: Resolve;
  busy: boolean;
  focus: string;
}) {
  return (
    <>
      {!ledger.issues.length && <p>No issues reported.</p>}
      {ledger.issues
        .slice()
        .sort((a, b) => Number(b.id === focus) - Number(a.id === focus))
        .map((i) => (
          <article key={i.id} className={i.id === focus ? "focused" : ""}>
            <header>
              <small className={i.severity === "BLOCKING" ? "warning" : ""}>
                {i.severity}
              </small>
              <small>{i.state}</small>
            </header>
            <strong>{i.issue_type.replaceAll("_", " ")}</strong>
            <p>{i.description}</p>
            {ledger.evidence_links
              .filter((l) => l.fact_id === i.fact_id)
              .map((e, n) => (
                <button
                  className="link"
                  key={n}
                  onClick={() => jump(e.span_id)}
                >
                  Source {n + 1} ↗
                </button>
              ))}
            {["OPEN", "DEFERRED"].includes(i.state) ? (
              <Decision issue={i} resolve={resolve} busy={busy} />
            ) : (
              <p>{String(i.resolution_json.resolution_note ?? "")}</p>
            )}
          </article>
        ))}
    </>
  );
}

export function Paper({
  review,
  jump,
  issue,
}: {
  review: C.DocumentReviewResponse;
  jump: Jump;
  issue: Jump;
}) {
  const [changesOnly, setChangesOnly] = useState(false);
  const annotated = review.clauses.filter(
    (c) =>
      c.has_agent_revisions ||
      c.accepted_text !== c.rejected_text ||
      c.comments.length > 0 ||
      c.linked_issue_ids.length > 0,
  );
  const redlines = review.clauses.filter(
    (c) => c.has_agent_revisions || c.accepted_text !== c.rejected_text,
  ).length;
  const commentCount = review.clauses.reduce(
    (sum, c) => sum + c.comments.length,
    0,
  );
  const visible = changesOnly ? annotated : review.clauses;
  return (
    <div className="paper">
      <small>Structured review · Version {review.version.version_num}</small>
      <h1>{review.document.filename}</h1>
      {!!review.clauses.length && (
        <header className="mb-4">
          <small>
            {redlines} redlines · {commentCount} comments · {annotated.length}{" "}
            annotated of {review.clauses.length} clauses
          </small>
          {!!annotated.length && (
            <button
              aria-pressed={changesOnly}
              onClick={() => setChangesOnly(!changesOnly)}
            >
              {changesOnly
                ? "Show all clauses"
                : `Changes & comments (${annotated.length})`}
            </button>
          )}
        </header>
      )}
      {!review.clauses.length && (
        <p>No structured text available. Open the original document.</p>
      )}
      {visible.map((c) => (
        <section className="my-6" key={c.anchor.id}>
          <small>
            {c.anchor.section_path}{" "}
            {c.has_prior_revisions && " · Prior revisions"}{" "}
            {c.has_agent_revisions && " · Agent revisions"}
          </small>
          <p className="whitespace-pre-wrap">
            {c.accepted_text !== c.rejected_text ? (
              <>
                <del>{c.rejected_text}</del> <ins>{c.accepted_text}</ins>
              </>
            ) : (
              c.accepted_text
            )}
            {c.cited_span_ids.map((s, n) => (
              <button className="link" key={s} onClick={() => jump(s)}>
                {" "}
                [{n + 1}]
              </button>
            ))}
          </p>
          {c.comments.map((m, n) => (
            <blockquote key={n}>
              {String(m.author ?? "Comment")}:{" "}
              {String(m.text ?? JSON.stringify(m))}
            </blockquote>
          ))}
          {c.linked_issue_ids.map((s, n) => (
            <button className="link warning" key={s} onClick={() => issue(s)}>
              Issue {n + 1} →
            </button>
          ))}
        </section>
      ))}
    </div>
  );
}
