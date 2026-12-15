import { useEffect, useState } from "react";
import { api } from "./api";
import type { ProposalSet } from "./IssueActions";

type Card = {
  item_id: string; para_id: string; fact_key: string; status: string;
  ranges: { start: number; end: number; prefix_ctx: string; suffix_ctx: string }[];
  old_value: string; proposed_value?: string; group: string; rationale: string;
  blocked_reasons: string[]; branch_guidance?: string;
  citations: { filename: string; span_id: string; version_id: string; verbatim_quote: string }[];
};
type Vote = { successor?: string; previous?: string; wording?: string; item: string; principal: string; action: string; reason: string };
type Page = {
  items: Card[]; base: string; history: Vote[]; writable: boolean;
  publication?: { version: string }; lead: boolean; stale: string[]; total: number;
};
type Props = {
  mid: string; refresh: () => void;
  jump: (span: string, quote: string, version: string) => void;
};

export function Queue(props: Props) {
  const { mid } = props;
  const [sets, list] = useState<ProposalSet[]>();
  const [selected, select] = useState(sessionStorage.getItem(mid + ":set"));
  const [error, fail] = useState("");
  useEffect(() => {
    api<{ proposals: ProposalSet[] }>("matters/" + mid + "/proposals")
      .then(data => list(data.proposals)).catch(e => fail(String(e)));
  }, [mid]);
  const pid = sets?.find(p => p.proposal_set_id === selected)?.proposal_set_id ?? sets?.[0]?.proposal_set_id;
  if (!pid) return <p>{error || (sets ? "No proposals. Preview a redraft in Issues." : "Loading queue…")}</p>;
  return <>
    <select aria-label="Proposal set" value={pid} onChange={e => {
      select(e.target.value);
      sessionStorage.setItem(mid + ":set", e.target.value);
    }}>
      {sets?.map(p => <option key={p.proposal_set_id} value={p.proposal_set_id}>
        {p.proposal_set_id.slice(0, 8)} · {p.items.length} changes {p.stale && "· stale"}
      </option>)}
    </select>
    <Review key={pid} pid={pid} {...props} />
  </>;
}

async function pages(path: string) {
  const page = await api<Page>(path + "/queue");
  while (page.items.length < page.total) {
    const next = await api<Page>(path + "/queue?offset=" + page.items.length);
    if (next.history.length !== page.history.length || !next.items.length)
      throw Error("Selection changed. Reload the queue.");
    page.items.push(...next.items);
  }
  return page;
}

function Diff({ item }: { item: Card }) {
  const range = item.ranges[0];
  return <div className="break-words">
    <small title={item.para_id}>
      {item.para_id.slice(0, 15)} {range && " · characters " + (range.start + 1) + "–" + range.end}
    </small>
    <p>{range?.prefix_ctx}<del>{item.old_value}</del> → <ins>{item.proposed_value ?? "Unresolved"}</ins>{range?.suffix_ctx}</p>
  </div>;
}

function Review({ pid, jump, refresh }: Props & { pid: string }) {
  const path = "proposals/" + pid;
  const [page, show] = useState<Page>();
  const [filter, apply] = useState("All");
  const [index, move] = useState(Number(sessionStorage.getItem(pid)));
  const [wording, edit] = useState("");
  const [reason, explain] = useState("");
  const [error, fail] = useState("");
  const [busy, wait] = useState(false);
  const [epoch, reload] = useState(0);
  useEffect(() => {
    let active = true;
    pages(path).then(p => active && show(p)).catch(e => active && fail(String(e)));
    return () => { active = false; };
  }, [path, epoch]);
  if (!page) return <p>{error || "Loading changes…"}</p>;
  const votes = new Map(page.history.map(v => [v.item, v.action]));
  const pending = page.items.filter(i => !votes.has(i.item_id));
  const rows = filter === "Remaining" ? pending : page.items.filter(i =>
    filter === "All" || i.status === filter || votes.get(i.item_id) === filter);
  const at = Math.max(0, Math.min(index, rows.length - 1));
  const item = rows[at];
  function go(n: number) {
    move(n);
    edit("");
    explain("");
    sessionStorage.setItem(pid, String(n));
  }
  const accepted = page.items.filter(i => votes.get(i.item_id) === "accept");
  const finance = page.items.filter(i => i.group === "financing");
  async function decide(action: string) {
    wait(true);
    fail("");
    try {
      const revision = page!.history.length;
      if (action === "apply") {
        await api(path + "/apply", { revision });
        refresh();
      } else if (action === "alternative") {
        await api(path + "/alternative", { item: item.item_id, wording, reason, revision });
        edit("");
        apply("All");
        go(page!.total - 1);
      } else {
        await api(path + "/recommend", { item: item.item_id, action, reason, revision });
        if (action === "request-alternative") {
          apply("All");
          go(page!.items.indexOf(item));
        }
      }
      show(await pages(path));
      explain("");
    } catch (e) { fail(String(e)); }
    finally { wait(false); }
  }
  return <section onKeyDown={e => {
    if (busy || !e.altKey || !["ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    const next = at + (e.key === "ArrowUp" ? -1 : 1);
    if (rows[next]) go(next);
  }}>
    <small>Alt + ↑ / ↓ · Previous / Next</small>
    <p>Base {page.base.slice(0, 8)} · {pending.length} remaining</p>
    {!page.publication && !!page.stale.length &&
      <p role="alert">Stale — {page.stale.map(s => s.split(":")[0]).join(", ")}</p>}
    {error && <p role="alert">{error}</p>}
    {page.publication ? <p role="status">Published tracked version {page.publication.version}</p>
      : page.lead && !page.stale.length && <details>
        <summary>Publish selection ({accepted.length})</summary>
        <p>Only these accepted changes will be tracked in a new version:</p>
        {accepted.map(i => <Diff key={i.item_id} item={i} />)}
        <button disabled={busy || !accepted.length} onClick={() => decide("apply")}>
          Publish tracked changes
        </button>
      </details>}
    <details>
      <summary>Decision history</summary>
      {page.history.map((v, n) => <p key={n}>{n + 1}. {v.item.slice(0, 8)} · {v.principal}
        {" · "}{v.action}: {v.reason} {v.successor && <>{v.previous} → {v.wording} ({v.successor.slice(0, 8)})</>}</p>)}
    </details>
    <button disabled={busy} onClick={() => {
      show(undefined);
      fail("");
      reload(epoch + 1);
    }}>Reload queue</button>
    <select disabled={busy} aria-label="Filter changes" value={filter} onChange={e => {
      apply(e.target.value);
      go(0);
    }}>
      {["All", "Remaining", "ready", "branch_review", "blocked", "conflict", "accept", "reject", "request-alternative"]
        .map(f => <option key={f}>{f}</option>)}
    </select>
    {!item ? <p>No matching changes.</p> : <>
      <p>
        <button disabled={busy || !at} onClick={() => go(at - 1)}>Previous</button>
        {at + 1} / {rows.length}
        <button disabled={busy || at + 1 === rows.length} onClick={() => go(at + 1)}>Next</button>
      </p>
      <article aria-live="polite">
        <b>{item.fact_key} · {item.status}</b>
        <Diff item={item} />
        <p>{item.rationale} · Group: {item.group}</p>
        {item.group === "financing" && <p>Review together: {finance.map(i => i.fact_key).join(", ")}</p>}
        <p>{item.blocked_reasons.join(", ")}</p>
        {item.citations.map(c => <button key={c.span_id} className="link"
          onClick={() => jump(c.span_id, c.verbatim_quote, c.version_id)}>{c.filename} ↗</button>)}
        {page.history.filter(v => v.item === item.item_id).map((v, n) =>
          <p key={n}>{v.principal} · {v.action}: {v.reason}</p>)}
      </article>
      {page.writable && !page.stale.length ? <>
        {item.status === "ready" && votes.get(item.item_id) === "request-alternative" && <>
          <input disabled={busy} aria-label="Alternative wording" value={wording} onChange={e => edit(e.target.value)} />
          <button disabled={busy || !reason.trim() || !wording.trim()}
            onClick={() => decide("alternative")}>
            Check and propose alternative
          </button>
        </>}
        <textarea disabled={busy} aria-label="Decision reason" value={reason} onChange={e => explain(e.target.value)} />
        {["accept", "reject", "request-alternative"].map(a =>
          <button key={a} disabled={busy || !reason.trim() || (a === "accept" && item.status !== "ready")}
            onClick={() => decide(a)}>{a}</button>)}
      </> : <p>Read only</p>}
    </>}
  </section>;
}
