import { useMemo, useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";
import { InlineCustomInfo, InlineIssueBox, extractUnfilledBlanks, type BlankField, type ApplyInstruction } from "./InlineBlocker";
import { IssueActions, type ProposalSet } from "./IssueActions";

type Jump = (id: string, quote?: string, version?: string) => void;

// Parse the projection as data. Never mount arbitrary document HTML.
function Redline({ clause, approved, fields }: {
  clause: C.ClauseReviewItem; approved: boolean; fields: BlankField[];
}) {
  const render = (text: string, offset = 0) => {
    const parts: React.ReactNode[] = [];
    let cursor = 0;
    fields.forEach((field, i) => {
      const pos = field.start - offset;
      if (pos < cursor || !text.startsWith(field.raw, pos)) return;
      const id = clause.anchor.id + "-" + field.id;
      parts.push(text.slice(cursor, pos), (
        <button className="term-link" key={id} title={field.label}
          aria-label={`Go to blank ${i + 1}: ${field.label}`}
          onClick={() => document.getElementById(id)?.focus()}>{i + 1}<span className="sr-only">{field.raw}</span></button>
      ));
      cursor = pos + field.raw.length;
    });
    return [...parts, text.slice(cursor)];
  };
  if (clause.accepted_text === clause.rejected_text) return <>{render(clause.accepted_text)}</>;
  const nodes = clause.raw_html
    ? Array.from(new DOMParser().parseFromString(clause.raw_html, "text/html").body.childNodes)
    : [];
  const projected = nodes.filter(n => n.nodeName !== "DEL").map(n => n.textContent).join("");
  if (!nodes.length || projected !== clause.accepted_text) {
    if (approved && !clause.has_prior_revisions) return <>{render(clause.accepted_text)}</>;
    return <><del>{clause.rejected_text}</del> <ins>{render(clause.accepted_text)}</ins></>;
  }
  let offset = 0;
  return <>{nodes.map((node, i) => {
    const author = node instanceof Element ? node.getAttribute("data-author") ?? "" : "";
    const text = node.textContent ?? "";
    const hide = approved && author === "ledger-ai";
    if (node.nodeName === "DEL") return hide ? null : <del key={i} title={author}>{text}</del>;
    const content = render(text, offset);
    offset += text.length;
    if (node.nodeName !== "INS") return content;
    return hide ? <mark key={i}>{content}</mark> : <ins key={i} title={author}>{content}</ins>;
  })}</>;
}

type Ref = {
  span_id: string;
  verbatim_quote: string;
  version?: string;
  filename?: string;
  locator?: {
    kind?: string;
    page?: number;
    sheet?: string;
    cell_ref?: string;
    section_path?: string;
  };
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
  /([^\n·]+?)\s*·\s*([^\n]+?):\s*[“"]([^\n]+?)[”"]\s*\[([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\]/gi;
const LEGACY_CITE_NO_UUID_RE =
  /([^\n·]+?\.(?:pdf|xlsx|docx))\s*·\s*([^\n]+?):\s*[“"]([^\n]+?)[”"]/gi;
const NEW_CITE_RE =
  /^Source:\s*(.+\.(?:xlsx|docx|pdf))\s+\((.+?)\)\s*[—–-]\s*[“"](.+)[”"]\s*$/i;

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
  original: string;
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
  if (author !== "ledger-ai") {
    return { kind: "counsel", badge: author, original: rawText, title: "", body: rawText, sources: [] };
  }

  function matchRef(filename: string, where: string, quote: string) {
    const candidates = clauseRefs.filter(r => !r.filename || r.filename === filename);
    // Equal values (especially zeros) do not identify a spreadsheet cell.
    if (where.includes("!")) {
      return candidates.find(r => formatLocator(r) === where);
    }
    return candidates.find(r => r.verbatim_quote === quote)
      ?? candidates.find(r => r.verbatim_quote.includes(quote));
  }
  const sources: ParsedSource[] = [];
  const seen = new Set<string>();
  const addSource = (src: ParsedSource) => {
    const key = `${src.span_id ?? ""}|${src.filename}|${src.quote}`;
    if (seen.has(key)) return;
    seen.add(key);
    sources.push(src);
  };

  function addReference(filename: string, location: string, quote: string) {
    const known = matchRef(filename, location.replace(/\s*=.*$/, "").trim(), quote);
    addSource(known ? sourceOf(known) : { filename, location, quote });
  }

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
    LEGACY_CITE_NO_UUID_RE.lastIndex = 0;
    let strippedNoUuid = line;
    let matchedNoUuid = false;
    while ((m = LEGACY_CITE_NO_UUID_RE.exec(line)) !== null) {
      matchedNoUuid = true;
      const filename = m[1].trim();
      const rawWhere = m[2].replace(/\s*·\s*(native|granite_docling_ocr|replay)\b/gi, "").trim();
      addReference(filename, rawWhere, m[3].trim());
      strippedNoUuid = strippedNoUuid.replace(m[0], "").trim();
    }
    if (matchedNoUuid) {
      const cleanedRest = cleanHumanText(strippedNoUuid)
        .replace(/^(?:Reconcile with|with)\s*$/i, "")
        .trim();
      if (cleanedRest) remainingLines.push(cleanedRest);
      continue;
    }
    const nm = NEW_CITE_RE.exec(line);
    if (nm) {
      addReference(nm[1].trim(), nm[2].trim(), nm[3].trim());
      continue;
    }
    remainingLines.push(line);
  }

  let body = cleanHumanText(remainingLines.join("\n"));
  let kind: ParsedComment["kind"] = "fill";
  let badge = "Filled from source";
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

  return { kind, badge, original: rawText, title, body, sources };
}
const ZERO_QUOTE_RE = /^[$€£]?\s*0(?:\.0+)?\s*$/;

function SourceChipButton({
  src,
  jump,
}: {
  src: ParsedSource;
  jump: Jump;
}) {
  return (
    <button
      type="button"
      className="source-chip"
      disabled={!src.span_id}
      onClick={(e) => {
        e.stopPropagation();
        if (src.span_id) {
          jump(src.span_id, src.quote, src.version);
        }
      }}
      title={`${src.filename} · ${src.location} · ${src.quote}`}
    >
      <span className="source-chip-head">
        <span className="source-chip-file">{src.filename}</span>
        {src.location && <span className="source-chip-loc">{src.location}</span>}
        <span aria-hidden="true">↗</span>
      </span>
      <span className="source-chip-quote">“{src.quote}”</span>
    </button>
  );
}

function SourceChips({
  sources,
  jump,
}: {
  sources: ParsedSource[];
  jump: Jump;
}) {
  if (!sources.length) return null;

  // Deduplicate exact (filename, location, quote) entries
  const unique: ParsedSource[] = [];
  const seenExact = new Set<string>();
  for (const s of sources) {
    const key = `${s.version ?? ""}|${s.filename}|${s.location}|${s.quote}`;
    if (seenExact.has(key)) continue;
    seenExact.add(key);
    unique.push(s);
  }

  // Separate zero-value spreadsheet rollup cells and repeated values so cards stay concise
  const isCellZero = (s: ParsedSource) =>
    s.location.includes("!") && ZERO_QUOTE_RE.test(s.quote);
  const nonZero = unique.filter((s) => !isCellZero(s));
  const zeroCells = unique.filter(isCellZero);

  // If there are many spreadsheet cells (e.g. SUM(C4:C14)), show the primary chips and collapse the rest
  const primary: ParsedSource[] = [];
  const secondary: ParsedSource[] = [];
  const seenPrimaryVal = new Set<string>();

  for (const s of nonZero) {
    const valKey = `${s.filename}|${s.quote}`;
    const isFormulaTotal = s.location.includes("=");
    if (isFormulaTotal) {
      primary.unshift(s);
      seenPrimaryVal.add(valKey);
    } else if (primary.length < 3 && !seenPrimaryVal.has(valKey)) {
      primary.push(s);
      seenPrimaryVal.add(valKey);
    } else {
      secondary.push(s);
    }
  }

  // Fallback if every single source was a zero cell
  if (!primary.length && zeroCells.length) {
    primary.push(zeroCells[0]);
    secondary.push(...zeroCells.slice(1));
  } else {
    secondary.push(...zeroCells);
  }

  return (
    <div className="margin-sources">
      {primary.map((src, si) => (
        <SourceChipButton key={`p-${si}`} src={src} jump={jump} />
      ))}
      {secondary.length > 0 && (
        <details
          className="margin-more-sources"
          onClick={(e) => e.stopPropagation()}
        >
          <summary>
            Show {secondary.length} more supporting{" "}
            {secondary.length === 1 ? "source" : "sources"}
            {zeroCells.length > 0 && primary.length > 0
              ? ` (${zeroCells.length} zero-value)`
              : ""}
          </summary>
          <div className="margin-sources">
            {secondary.map((src, si) => (
              <SourceChipButton key={`s-${si}`} src={src} jump={jump} />
            ))}
          </div>
        </details>
      )}
    </div>
  );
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
      i.description?.includes("pending image reading"),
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

const TOPIC_MATCHERS: Array<{
  titles: string[];
  clausePattern: RegExp;
  factPatterns: RegExp[];
}> = [
  {
    titles: ["issue prices", "exhibit a"],
    clausePattern: /purchase price|principal|convertible|exhibit a/i,
    factPatterns: [/^safe:/i],
  },
  {
    titles: ["closing window conflict", "protected revision", "additional closings"],
    clausePattern: /additional closings?|closing window|\bdays\b/i,
    factPatterns: [/^additional_closing_days$/i],
  },
  {
    titles: ["vesting exceptions"],
    clausePattern: /vesting|acceleration/i,
    factPatterns: [/vesting/i, /acceleration/i],
  },
  {
    titles: ["expense cap"],
    clausePattern: /reasonable fees|expenses?|counsel/i,
    factPatterns: [/^fees$/i],
  },
  {
    titles: ["director designations"],
    clausePattern: /board of directors|director|observer/i,
    factPatterns: [/^board/i, /^observer$/i],
  },
  {
    titles: ["plan reconciliation"],
    clausePattern: /stock plan|reserved|options/i,
    factPatterns: [/^pool_percent$/i, /^plan_reserve$/i, /^options_outstanding$/i],
  },
  {
    titles: ["common authorization"],
    clausePattern: /common stock/i,
    factPatterns: [/^authorized_common/i, /^common_/i],
  },
];

function shortSectionPath(path: string): string {
  if (!path) return "";
  const parts = path
    .split(/\s*\/\s*/)
    .map((p) => p.trim())
    .filter(Boolean);
  if (parts.length <= 1) {
    return path.length > 90 ? path.slice(0, 87).trimEnd() + "…" : path;
  }
  const concise = parts.filter((p) => p.length <= 85);
  const picked = concise.length ? concise : [parts[0]];
  const joined = picked.join(" / ");
  return joined.length > 110 ? joined.slice(0, 107).trimEnd() + "…" : joined;
}

function matchClauseIssues(
  clause: C.ClauseReviewItem,
  parsedComments: ParsedComment[],
  clauseOpenItems: OpenItemMeta[],
  ledger?: C.MatterLedgerResponse,
): C.LedgerIssue[] {
  if (!ledger?.issues.length) return [];
  if (!clause.linked_issue_ids.length && !parsedComments.length && !clauseOpenItems.length) return [];
  const openIssues = ledger.issues.filter((i) => i.state === "OPEN");
  if (!openIssues.length) return [];

  const factById = new Map(ledger.facts.map((f) => [f.id, f]));
  const hasOpenComment = parsedComments.some((pc) => pc.kind === "open_item");
  const openTitles = parsedComments
    .filter((pc) => pc.kind === "open_item")
    .map((pc) => pc.title.toLowerCase())
    .filter(Boolean);
  const missingFactKeys = new Set(
    clauseOpenItems
      .map((o) => o.missing_fact_key?.toLowerCase())
      .filter((k): k is string => !!k),
  );

  const matched = new Map<string, C.LedgerIssue>();

  // 1. Directly linked open issues anchored on this exact clause
  for (const id of clause.linked_issue_ids) {
    const found = openIssues.find((i) => i.id === id);
    if (!found) continue;
    matched.set(found.id, found);
  }

  // 2. Matter-level CROSS_DOCUMENT_CONFLICT issues strictly scoped to THIS clause's open item
  // (Never match by shared PDF page span_id, because one Term Sheet page backs many unrelated clauses.)
  if (hasOpenComment || missingFactKeys.size > 0) {
    for (const iss of openIssues) {
      if (matched.has(iss.id)) continue;
      if (typeof iss.resolution_json?.reading === "string") continue;
      if (iss.issue_type !== "CROSS_DOCUMENT_CONFLICT") continue;

      const factKey = iss.fact_id ? factById.get(iss.fact_id)?.fact_key ?? "" : "";
      if (factKey && missingFactKeys.has(factKey.toLowerCase())) {
        matched.set(iss.id, iss);
        continue;
      }

      if (!openTitles.length) continue;
      const hay = `${factKey} ${iss.description}`;
      for (const rule of TOPIC_MATCHERS) {
        if (
          openTitles.some((t) => rule.titles.includes(t)) &&
          rule.clausePattern.test(clause.accepted_text) &&
          rule.factPatterns.some((re) => re.test(hay))
        ) {
          matched.set(iss.id, iss);
          break;
        }
      }
    }
  }

  return Array.from(matched.values()).sort((a, b) => {
    const score = (i: C.LedgerIssue) =>
      (i.issue_type === "CROSS_DOCUMENT_CONFLICT" ? 4 : 0) +
      (i.fact_id ? 2 : 0) +
      (i.severity === "BLOCKING" ? 1 : 0);
    return score(b) - score(a);
  });
}

function sourceOf(r: Ref): ParsedSource {
  return {
    span_id: r.span_id, version: r.version,
    filename: r.filename || "Source document", location: formatLocator(r), quote: r.verbatim_quote,
  };
}

function groupByAnchor<T extends { result_anchor?: string; anchor: string }>(entries: T[]) {
  const groups = new Map<string, T[]>();
  for (const entry of entries) {
    const id = entry.result_anchor || entry.anchor;
    const items = groups.get(id) ?? [];
    items.push(entry);
    groups.set(id, items);
  }
  return groups;
}

function reviewRows(review: C.DocumentReviewResponse, ledger?: C.MatterLedgerResponse) {
  const meta = review.version.metadata_json;
  const edits = groupByAnchor((meta?.edits as Edit[]) ?? []);
  const openItems = groupByAnchor((meta?.open_items as OpenItemMeta[]) ?? []);
  const approved = new Set(review.approved_fill_anchors);
  const links = meta?.review_links as Record<string, { fill?: Ref[]; item?: Ref[] }> | undefined;
  const byId = new Map(ledger?.issues.map(i => [i.id, i]));
  return review.clauses.map(c => {
    const id = c.anchor.id;
    const items = openItems.get(id) ?? [];
    const changes = edits.get(id) ?? [];
    const fills = changes.filter(e => e.disposition !== "EXPLICIT_ASSUMPTION");
    const fillRefs = [...(links?.[id]?.fill ?? []), ...fills.flatMap(e => e.citations ?? [])];
    const itemRefs = [...(links?.[id]?.item ?? []), ...items.flatMap(o => o.citations ?? [])];
    const refs = [...fillRefs, ...itemRefs];
    const comments = c.comments.filter((m, index, list) => {
      const generated = m.author === "ledger-ai" || (
        String(m.author).startsWith("Counsel: ") && m.text === "Human amendment; not evidence verified"
      );
      return !generated || list.findIndex(n => n.author === m.author && n.text === m.text) === index;
    }).map(m => parseComment(String(m.text ?? ""), String(m.author || "Comment"), refs));
    const fillNotes = comments.filter(p => p.kind === "fill");
    const other = comments.filter(p => p.kind === "assumption" || p.kind === "counsel");
    const linked = c.linked_issue_ids.map(key => byId.get(key));
    const tickets = linked.filter(i => i?.issue_type === "OPEN_ITEM" && !i.fact_id);
    const notes = comments.filter(p => p.kind === "open_item" && !tickets.some(i =>
      i && i.state !== "OPEN" && i.description.trim() === p.original.trim(),
    ));
    const issues = matchClauseIssues(c, notes, items, ledger);
    const hasFill = fills.length > 0 || fillNotes.length > 0 || fillRefs.length > 0;
    const done = hasFill && approved.has(id);
    const unknown = c.linked_issue_ids.filter(key => !byId.has(key));
    const blanks = extractUnfilledBlanks(c.accepted_text);
    const needsCounsel = !!(notes.length || issues.length || unknown.length ||
      (blanks.length && review.document.role === "target_docx"));
    const pending = needsCounsel || (hasFill && !done) || other.some(p => p.kind === "assumption");
    const changed = c.has_agent_revisions || c.accepted_text !== c.rejected_text;
    const annotated = pending || changed || done || other.length > 0;
    return {
      c, fills, fillNotes, fillRefs, itemRefs, notes, other, issues, unknown, hasFill, done,
      needsCounsel, pending, changed, annotated, blanks,
    };
  });
}

export function Paper({
  review,
  jump,
  issue,
  ledger,
  busy,
  resolve,
  onApplyInstruction,
}: {
  review: C.DocumentReviewResponse;
  jump: Jump;
  issue: Jump;
  ledger?: C.MatterLedgerResponse;
  busy?: boolean;
  resolve?: Resolve;
  onApplyInstruction?: (clause: C.ClauseReviewItem, ...args: Parameters<ApplyInstruction>) => Promise<boolean>;
}) {
  const [changesOnly, setChangesOnly] = useState(false);
  const [activeClause, setActiveClause] = useState<string>("");
  const rows = useMemo(() => reviewRows(review, ledger), [review, ledger]);
  const uniqueSlots = useMemo(() => {
    const counts = new Map<string, number>();
    for (const row of rows) {
      for (const { raw } of row.blanks) counts.set(raw, (counts.get(raw) ?? 0) + 1);
    }
    return new Set([...counts].filter(([, count]) => count === 1).map(([raw]) => raw));
  }, [rows]);
  const annotated = rows.filter(r => r.annotated);
  const redlines = review.clauses.filter(
    (c) => c.has_agent_revisions || c.accepted_text !== c.rejected_text,
  ).length;
  const commentCount = review.clauses.reduce(
    (sum, c) => sum + c.comments.length,
    0,
  );
  const hasMargin = annotated.length > 0;
  const visible = changesOnly ? annotated : rows;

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
      {visible.map(row => {
        const { c, fills: clauseEdits, issues: matchedIssues, changed: hasRedline } = row;
        const parsedComments = [...row.fillNotes, ...row.notes, ...row.other];
        const structuredRefs = [...row.fillRefs, ...row.itemRefs];
        const matchedIds = new Set(matchedIssues.map((i) => i.id));
        const hasOpenComment = parsedComments.some((pc) => pc.kind === "open_item");
        const firstOpenCommentIdx = parsedComments.findIndex(
          (pc) => pc.kind === "open_item",
        );
        const hasCards =
          c.comments.length > 0 ||
          clauseEdits.length > 0 ||
          matchedIssues.length > 0 ||
          c.linked_issue_ids.length > 0;
        const isActive = activeClause === c.anchor.id;
        const sectionLabel = shortSectionPath(c.anchor.section_path);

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
          : c.comments.length > 0 ||
              matchedIssues.length > 0 ||
              c.linked_issue_ids.length > 0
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
              <small
                className="clause-section-path"
                title={c.anchor.section_path}
              >
                {sectionLabel}
                {c.has_prior_revisions && " · Prior revisions"}
                {c.has_agent_revisions && " · Agent revisions"}
              </small>
              <p className="whitespace-pre-wrap">
                <Redline clause={c} approved={false}
                  fields={onApplyInstruction && (hasOpenComment || matchedIssues.length) ? extractUnfilledBlanks(c.accepted_text) : []} />
                {c.cited_span_ids.filter(s => !structuredRefs.some(r => r.span_id === s)).map((s, i) => (
                  <button className="link" key={s} onClick={() => jump(s)}> [{i + 1}]</button>
                ))}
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
                  const attachInlineBlockers =
                    pc.kind === "open_item" && idx === firstOpenCommentIdx;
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
                        <SourceChips sources={cardSources} jump={jump} />
                      )}
                      {attachInlineBlockers && matchedIssues.length > 0 && (
                        <div className="inline-blockers-stack">
                          {matchedIssues.map((mi) => {
                            const linkedIdx = c.linked_issue_ids.indexOf(mi.id);
                            return (
                              <InlineIssueBox
                                key={mi.id}
                                issue={mi}
                                issueLabel={
                                  linkedIdx >= 0 ? `Issue ${linkedIdx + 1} →` : undefined
                                }
                                jump={jump}
                                resolve={resolve}
                                busy={busy}
                                onOpenIssue={issue}
                              />
                            );
                          })}
                        </div>
                      )}
                      {pc.kind === "open_item" && onApplyInstruction && (
                        <InlineCustomInfo
                          sectionLabel={sectionLabel}
                          title={pc.title}
                          clauseText={c.accepted_text}
                          uniqueSlots={uniqueSlots}
                          anchor={c.anchor.id} blanks={extractUnfilledBlanks(c.accepted_text)}
                          tracked={!!review.edit_dependencies}
                          busy={busy}
                          onApplyInstruction={(...args) => onApplyInstruction(c, ...args)}
                        />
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
                        <SourceChips
                          sources={(ed.citations || []).map((r) => ({
                            span_id: r.span_id,
                            version: r.version,
                            filename: r.filename || "Source PDF",
                            location: formatLocator(r),
                            quote: r.verbatim_quote,
                          }))}
                          jump={jump}
                        />
                      </div>
                    ))}
                  </div>
                )}
                {!hasOpenComment && matchedIssues.length > 0 && (
                  <div
                    className="margin-card margin-open_item"
                    onClick={() => setActiveClause(c.anchor.id)}
                  >
                    <span className="margin-arrow" aria-hidden="true" />
                    <div className="margin-head">
                      <span className="margin-badge badge-open_item">
                        Blocking issue{matchedIssues.length > 1 ? "s" : ""}
                      </span>
                    </div>
                    <div className="inline-blockers-stack">
                      {matchedIssues.map((mi) => {
                        const linkedIdx = c.linked_issue_ids.indexOf(mi.id);
                        return (
                          <InlineIssueBox
                            key={mi.id}
                            issue={mi}
                            issueLabel={
                              linkedIdx >= 0 ? `Issue ${linkedIdx + 1} →` : undefined
                            }
                            jump={jump}
                            resolve={resolve}
                            busy={busy}
                            onOpenIssue={issue}
                          />
                        );
                      })}
                    </div>
                    {onApplyInstruction && (
                      <InlineCustomInfo
                        sectionLabel={sectionLabel}
                        clauseText={c.accepted_text}
                        uniqueSlots={uniqueSlots}
                          anchor={c.anchor.id} blanks={extractUnfilledBlanks(c.accepted_text)}
                          tracked={!!review.edit_dependencies}
                        busy={busy}
                        onApplyInstruction={(...args) => onApplyInstruction(c, ...args)}
                      />
                    )}
                  </div>
                )}
                {c.linked_issue_ids
                  .filter((s) => !matchedIds.has(s))
                  .map((s, n) => {
                    const linked = ledger?.issues.find((i) => i.id === s);
                    if (
                      hasOpenComment &&
                      linked?.issue_type === "OPEN_ITEM" &&
                      !linked.fact_id
                    ) {
                      return null;
                    }
                    return (
                      <button
                        className="link warning margin-issue"
                        key={s}
                        onClick={() => issue(s)}
                      >
                        {linked?.state === "RESOLVED"
                          ? `Resolved issue ${n + 1} →`
                          : `Issue ${n + 1} →`}
                      </button>
                    );
                  })}
              </aside>
            )}
          </section>
        );
      })}
    </div>
  );
}
