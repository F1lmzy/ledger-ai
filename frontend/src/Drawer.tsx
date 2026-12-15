import { useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";
import { IssueActions, type ProposalSet } from "./IssueActions";

type Jump = (id: string, quote?: string, version?: string) => void;

// Parse the projection as data. Never mount arbitrary document HTML.
function Redline({ clause }: { clause: C.ClauseReviewItem }) {
  if (!clause.raw_html) return <><del>{clause.rejected_text}</del> <ins>{clause.accepted_text}</ins></>;
  const nodes = new DOMParser().parseFromString(clause.raw_html, "text/html").body.childNodes;
  return <>{Array.from(nodes).map((node, i) => {
    const author = node instanceof Element ? node.getAttribute("data-author") ?? "" : "";
    if (node.nodeName === "INS") return <ins key={i} title={author}>{node.textContent}</ins>;
    if (node.nodeName === "DEL") return <del key={i} title={author}>{node.textContent}</del>;
    return node.textContent;
  })}</>;
}

type Ref = {
  span_id: string;
  verbatim_quote: string;
  version?: string;
  filename?: string;
  locator?: { kind?: string; page?: number; sheet?: string; cell_ref?: string; section_path?: string };
};
type Edit = {
  anchor: string;
  result_anchor?: string;
  original?: string;
  replacement?: string;
  fact?: string;
  disposition?: string;
  comment?: string;
  citations: Ref[];
};
type OpenItemMeta = {
  anchor: string;
  result_anchor?: string;
  missing_fact_key?: string;
  citations?: Ref[];
};

const UUID_RE = /\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/gi;
const LEGACY_CITE_RE =
  /([^\n·]+?)\s*·\s*([^:\n]+?):\s*[“"]([^”"\n]+)[”"]\s*\[([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\]/gi;
const NEW_CITE_RE =
  /^Source:\s*([^\n(]+?)\s*\(([^)\n]+)\)\s*[—–-]\s*[“"]([^”"\n]+)[”"]\s*$/i;

type ParsedSource = {
  span_id?: string;
  version?: string;
  filename: string;
  location: string;
  quote: string;
};

type ParsedComment = {
  kind: "fill" | "open_item" | "assumption" | "counsel";
  badge: string;
  author: string;
  title: string;
  body: string;
  sources: ParsedSource[];
};

function formatLocator(ref: Ref): string {
  const loc = ref.locator;
  if (!loc) return "";
  if (loc.kind === "pdf" && loc.page) return `p. ${loc.page}`;
  if (loc.kind === "xlsx" && loc.sheet && loc.cell_ref) return `${loc.sheet}!${loc.cell_ref}`;
  if (loc.section_path) return loc.section_path;
  return "";
}

function cleanHumanText(text: string): string {
  return text
    .replace(/\s*\[[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\]/gi, "")
    .replace(UUID_RE, "")
    .replace(/\s*\b(native|granite_docling_ocr|replay)\b/gi, "")
    .replace(/[ \t]{2,}/g, " ")
    .replace(/\n{3,}/g, "\n\n")
    .trim();
}

function parseComment(
  rawText: string,
  author: string,
  clauseRefs: Ref[],
): ParsedComment {
  const sources: ParsedSource[] = [];
  const seen = new Set<string>();
  const addSource = (src: ParsedSource) => {
    const key = `${src.span_id ?? ""}|${src.filename}|${src.quote}`;
    if (seen.has(key)) return;
    seen.add(key);
    sources.push(src);
  };

  // Extract inline legacy citations (`Filename · p.2 · native: “quote” [uuid]`)
  const remainingLines: string[] = [];
  for (const rawLine of rawText.split("\n")) {
    const line = rawLine.trim();
    if (!line) continue;
    let matchedLine = false;
    LEGACY_CITE_RE.lastIndex = 0;
    let m: RegExpExecArray | null;
    let stripped = line;
    while ((m = LEGACY_CITE_RE.exec(line)) !== null) {
      matchedLine = true;
      const filename = m[1].trim();
      const where = m[2].replace(/\s*·\s*(native|granite_docling_ocr|replay)\b/gi, "").trim();
      const quote = m[3].trim();
      const spanId = m[4];
      const known = clauseRefs.find((r) => r.span_id === spanId);
      addSource({
        span_id: spanId,
        version: known?.version,
        filename: known?.filename || filename,
        location: formatLocator(known || ({} as Ref)) || where,
        quote,
      });
      stripped = stripped.replace(m[0], "").trim();
    }
    if (matchedLine) {
      const cleanedRest = cleanHumanText(stripped).replace(/^(?:Reconcile with|with)\s*$/i, "").trim();
      if (cleanedRest) remainingLines.push(cleanedRest);
      continue;
    }
    const nm = NEW_CITE_RE.exec(line);
    if (nm) {
      const filename = nm[1].trim();
      const where = nm[2].trim();
      const quote = nm[3].trim();
      const known = clauseRefs.find(
        (r) =>
          (r.filename === filename || !r.filename) &&
          (r.verbatim_quote === quote || r.verbatim_quote.includes(quote)),
      );
      addSource({
        span_id: known?.span_id,
        version: known?.version,
        filename,
        location: formatLocator(known || ({} as Ref)) || where,
        quote,
      });
      continue;
    }
    remainingLines.push(line);
  }

  let body = cleanHumanText(remainingLines.join("\n"));
  let kind: ParsedComment["kind"] = author === "ledger-ai" ? "fill" : "counsel";
  let badge = author === "ledger-ai" ? "Filled from source" : author;
  let title = "";

  if (/^Agent Open Item\s*[·:]/i.test(body)) {
    kind = "open_item";
    badge = "Needs counsel review";
    body = body.replace(/^Agent Open Item\s*[·:]\s*/i, "");
    const colon = body.indexOf(":");
    if (colon > 0 && colon < 60) {
      title = body.slice(0, colon).trim();
      body = body.slice(colon + 1).trim();
    }
    body = body.replace(/\.\s*Request:\s*Counsel confirmation\.?$/i, "").trim();
  } else if (/^Agent Assumption\s*:/i.test(body)) {
    kind = "assumption";
    badge = "Assumption";
    body = body.replace(/^Agent Assumption\s*:\s*/i, "").trim();
  } else if (/^Filled\s+[“"]/i.test(body)) {
    kind = "fill";
    badge = "Filled from source";
  }

  return { kind, badge, author, title, body, sources };
}
function factText(f: C.DealFact) {
  const alternatives = f.metadata_json?.values;
  if (f.status === "conflicting" && Array.isArray(alternatives) && alternatives.length > 1) {
    return alternatives.join(" vs ");
  }
  const value = f.display_value ?? f.normalized_value;
  if (value == null) return "Not established";
  return typeof value === "object" ? JSON.stringify(value) : String(value);
}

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
        <article key={f.id} id={f.id}>
          <header>
            <strong>{f.fact_key.replaceAll("_", " ")}</strong>
            <small className={f.status === "verified" ? "good" : ""}>
              {f.status.replaceAll("_", " ")}
            </small>
          </header>
          <h2>
            {factText(f)} {f.unit}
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

export function Issues({
  ledger,
  jump,
  resolve,
  busy,
  focus,
  mid,
  targetDocId,
  proposals,
  openHistory,
  refresh,
}: {
  ledger: C.MatterLedgerResponse;
  jump: Jump;
  resolve: Resolve;
  busy: boolean;
  focus: string;
  mid?: string;
  targetDocId?: string;
  proposals?: ProposalSet[];
  openHistory?: () => void;
  refresh?: () => void;
}) {
  const [verifying, setVerifying] = useState(false);
  const [verifyMsg, setVerifyMsg] = useState("");
  const pendingCrops = ledger.issues.filter(
    (i) =>
      i.state === "OPEN" &&
      typeof i.resolution_json.reading === "string" &&
      i.description.includes("pending image reading"),
  ).length;

  async function verifyAllCrops() {
    if (!mid || verifying) return;
    setVerifying(true);
    setVerifyMsg("Running DeepSeek OCR cross-check…");
    let totalMatched = 0;
    let totalMismatched = 0;
    let totalFailed = 0;
    try {
      for (let round = 0; round < 10; round++) {
        const res = await api<{
          checked: number;
          matched: number;
          mismatched: number;
          failed: number;
          remaining: number;
          model: string;
        }>(`matters/${mid}/crosscheck?limit=40`, {});
        totalMatched += res.matched;
        totalMismatched += res.mismatched;
        totalFailed += res.failed;
        setVerifyMsg(
          `Verified (${res.model}): ${totalMatched} matched, ${totalMismatched} mismatches${totalFailed ? `, ${totalFailed} unavailable` : ""}${res.remaining ? ` · ${res.remaining} left…` : ""}`,
        );
        refresh?.();
        if (res.remaining === 0 || res.checked === 0) break;
      }
    } catch (err) {
      setVerifyMsg(String(err));
    } finally {
      setVerifying(false);
    }
  }

  return (
    <>
      {pendingCrops > 0 && mid && !busy && (
        <article>
          <button disabled={verifying} onClick={verifyAllCrops}>
            {verifying
              ? "Verifying OCR crops…"
              : `Auto-verify ${pendingCrops} OCR crops with DeepSeek`}
          </button>
          {verifyMsg && <p role="status">{verifyMsg}</p>}
        </article>
      )}
      {!pendingCrops && verifyMsg && <p role="status">{verifyMsg}</p>}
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
            {typeof i.resolution_json.reading === "string" ? (
              <button onClick={() => jump(
                String(i.resolution_json.reading), undefined, String(i.resolution_json.version)
              )}>
                Inspect crop
              </button>
            ) : (
              <IssueActions
                issue={i}
                mid={mid}
                targetDocId={targetDocId}
                savedProposal={proposals?.find((p) => p.issue_id === i.id)}
                jump={jump}
                openHistory={openHistory}
                resolve={resolve}
                busy={busy}
              />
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
  const [activeClause, setActiveClause] = useState<string>("");
  const allEdits = (review.version.metadata_json?.edits as Edit[] | undefined) ?? [];
  const allOpenItems =
    (review.version.metadata_json?.open_items as OpenItemMeta[] | undefined) ?? [];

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
  const hasMargin = annotated.length > 0;
  const visible = changesOnly ? annotated : review.clauses;

  return (
    <div className={hasMargin ? "paper paper-with-margin" : "paper"}>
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
      {visible.map((c) => {
        const clauseEdits = allEdits.filter(
          (e) => (e.result_anchor ?? e.anchor) === c.anchor.id,
        );
        const clauseOpenItems = allOpenItems.filter(
          (o) => (o.result_anchor ?? o.anchor) === c.anchor.id,
        );
        const structuredRefs: Ref[] = [
          ...clauseEdits.flatMap((e) => e.citations || []),
          ...clauseOpenItems.flatMap((o) => o.citations || []),
        ];
        const hasRedline = c.has_agent_revisions || c.accepted_text !== c.rejected_text;
        const hasCards =
          c.comments.length > 0 ||
          clauseEdits.length > 0 ||
          c.linked_issue_ids.length > 0;
        const isActive = activeClause === c.anchor.id;

        const parsedComments = c.comments.map((m) =>
          parseComment(
            String(m.text ?? JSON.stringify(m)),
            String(m.author ?? "Comment"),
            structuredRefs,
          ),
        );

        // Attach structured citations from clauseEdits/openItems that were not parsed inline
        const citedKeys = new Set(
          parsedComments.flatMap((pc) =>
            pc.sources.map((s) => `${s.span_id ?? ""}|${s.quote}`),
          ),
        );
        const extraRefs: ParsedSource[] = [];
        const seenExtra = new Set<string>();
        for (const r of structuredRefs) {
          const k = `${r.span_id}|${r.verbatim_quote}`;
          if (citedKeys.has(k) || seenExtra.has(k)) continue;
          seenExtra.add(k);
          extraRefs.push({
            span_id: r.span_id,
            version: r.version,
            filename: r.filename || "Source document",
            location: formatLocator(r),
            quote: r.verbatim_quote,
          });
        }

        const rowTone = hasRedline
          ? "clause-edited"
          : c.comments.length > 0 || c.linked_issue_ids.length > 0
            ? "clause-flagged"
            : "";

        return (
          <section
            className={`clause-row ${rowTone} ${isActive ? "clause-active" : ""}`}
            key={c.anchor.id}
            id={c.anchor.id}
            onMouseEnter={() => hasCards && setActiveClause(c.anchor.id)}
            onMouseLeave={() => isActive && setActiveClause("")}
          >
            <div className="clause-body">
              <small>
                {c.anchor.section_path}
                {c.has_prior_revisions && " · Prior revisions"}
                {c.has_agent_revisions && " · Agent revisions"}
              </small>
              <p className="whitespace-pre-wrap">
                {c.accepted_text !== c.rejected_text ? (
                  <Redline clause={c} />
                ) : (
                  c.accepted_text
                )}
                {c.cited_span_ids.map((s, n) => {
                  const refs = structuredRefs.filter((ref) => ref.span_id === s);
                  if (!refs.length) {
                    const marker = "” [" + s + "]";
                    const cited = c.comments
                      .map((m) => String(m.text))
                      .find((text) => text.includes(marker));
                    const passage = cited?.split(marker)[0].split(": “").at(-1);
                    return (
                      <button
                        className="link"
                        key={s}
                        title={passage}
                        onClick={() => jump(s, passage)}
                      >
                        {" "}
                        [{n + 1}]
                      </button>
                    );
                  }
                  return refs
                    .filter(
                      (r, i) =>
                        refs.findIndex((x) => x.verbatim_quote === r.verbatim_quote) === i,
                    )
                    .map((r, i) => (
                      <button
                        className="link"
                        key={s + i}
                        title={(r.filename || "Source") + ": " + r.verbatim_quote}
                        onClick={() => jump(s, r.verbatim_quote, r.version)}
                      >
                        {" "}
                        [{n + 1}
                        {i ? "." + (i + 1) : ""}]
                      </button>
                    ));
                })}
              </p>
            </div>

            {hasMargin && (
              <aside className="clause-margin" aria-label="Clause comments">
                {parsedComments.map((pc, idx) => {
                  const cardSources =
                    idx === 0 && extraRefs.length
                      ? [...pc.sources, ...extraRefs]
                      : pc.sources;
                  const matchingEdit =
                    pc.kind === "fill" ? clauseEdits[idx] ?? clauseEdits[0] : undefined;
                  return (
                    <div
                      key={idx}
                      className={`margin-card margin-${pc.kind}`}
                      onClick={() => setActiveClause(c.anchor.id)}
                    >
                      <span className="margin-arrow" aria-hidden="true" />
                      <div className="margin-head">
                        <span className={`margin-badge badge-${pc.kind}`}>
                          {pc.badge}
                        </span>
                        {pc.title && <strong className="margin-title">{pc.title}</strong>}
                      </div>
                      {matchingEdit?.original && matchingEdit?.replacement && (
                        <div className="diff-pill">
                          <del>{matchingEdit.original}</del>
                          <span aria-hidden="true"> → </span>
                          <ins>{matchingEdit.replacement}</ins>
                        </div>
                      )}
                      {pc.body && <p className="margin-body">{pc.body}</p>}
                      {cardSources.length > 0 && (
                        <div className="margin-sources">
                          {cardSources.map((src, si) => (
                            <button
                              type="button"
                              key={si}
                              className="source-chip"
                              disabled={!src.span_id}
                              onClick={(e) => {
                                e.stopPropagation();
                                if (src.span_id) {
                                  jump(src.span_id, src.quote, src.version);
                                }
                              }}
                              title={`Open ${src.filename}${src.location ? ` (${src.location})` : ""} at exact line`}
                            >
                              <span className="source-chip-head">
                                <span className="source-chip-file">{src.filename}</span>
                                {src.location && (
                                  <span className="source-chip-loc">{src.location}</span>
                                )}
                                <span aria-hidden="true">↗</span>
                              </span>
                              <span className="source-chip-quote">“{src.quote}”</span>
                            </button>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
                {!parsedComments.length && clauseEdits.length > 0 && (
                  <div className="margin-card margin-fill">
                    <span className="margin-arrow" aria-hidden="true" />
                    <div className="margin-head">
                      <span className="margin-badge badge-fill">Filled from source</span>
                    </div>
                    {clauseEdits.map((ed, ei) => (
                      <div key={ei}>
                        {ed.original && ed.replacement && (
                          <div className="diff-pill">
                            <del>{ed.original}</del>
                            <span aria-hidden="true"> → </span>
                            <ins>{ed.replacement}</ins>
                          </div>
                        )}
                        <div className="margin-sources">
                          {(ed.citations || []).map((r, ri) => (
                            <button
                              type="button"
                              key={ri}
                              className="source-chip"
                              onClick={() => jump(r.span_id, r.verbatim_quote, r.version)}
                            >
                              <span className="source-chip-head">
                                <span className="source-chip-file">
                                  {r.filename || "Source PDF"}
                                </span>
                                {formatLocator(r) && (
                                  <span className="source-chip-loc">{formatLocator(r)}</span>
                                )}
                                <span aria-hidden="true">↗</span>
                              </span>
                              <span className="source-chip-quote">“{r.verbatim_quote}”</span>
                            </button>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
                {c.linked_issue_ids.map((s, n) => (
                  <button
                    className="link warning margin-issue"
                    key={s}
                    onClick={() => issue(s)}
                  >
                    Issue {n + 1} →
                  </button>
                ))}
              </aside>
            )}
          </section>
        );
      })}
    </div>
  );
}
