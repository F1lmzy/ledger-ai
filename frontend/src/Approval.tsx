import { useEffect, useState } from "react";
import { api, sha256Hex } from "./api";

export type Blocker = {
  evidence: string;
  reason: string;
  message: string;
  document?: string;
};

type Receipt = {
  preview_id: string;
  digest: string;
  principal: string;
  approved_at: string;
  status: string;
  version_id: string;
};

type Checklist = {
  version: string;
  fingerprint: string;
  status: string;
  lead: boolean;
  blockers: Blocker[];
  history: Receipt[];
};

export function useReadiness(id: string | undefined, revision: number, watching: boolean) {
  const [data, setData] = useState<Checklist>();
  useEffect(() => {
    setData(undefined);
    if (!id) return;
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      const result = await api<Checklist>("documents/" + id + "/readiness", undefined, ctrl.signal)
        .catch(() => undefined);
      if (ctrl.signal.aborted) return;
      setData(result);
      timer = setTimeout(load, watching ? 5000 : 30000);
    }
    void load();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [id, revision, watching]);
  return data;
}

type Props = {
  data: Checklist;
  id: string;
  refresh: () => void;
};

function Controls({ data, id, refresh }: Props) {
  const path = "documents/" + id;
  const [accept, setAccept] = useState(false);
  const [selection, select] = useState<{ preview: string; digest: string }>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const current = data.history.find(r => r.status === "approved");
  const reason = data.blockers.length ? "Resolve the checklist before previewing." :
    !data.lead ? "Only the matter lead can preview and approve." : "";

  async function preview() {
    select(undefined);
    const response = await fetch("/api/" + path + "/distribution-preview", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        fingerprint: data.fingerprint,
        disposition: "accept_all_inline_revisions",
      }),
    });
    if (!response.ok) throw Error((await response.json()).detail);
    const preview = response.headers.get("X-Preview");
    const bytes = await response.arrayBuffer();
    const digest = await sha256Hex(bytes);
    if (!preview || digest !== response.headers.get("X-SHA256")) {
      throw Error("PDF verification failed. Refresh and try again.");
    }
    const link = document.createElement("a");
    link.href = URL.createObjectURL(new Blob([bytes], { type: "application/pdf" }));
    link.download = "preview-not-approved-" + preview + ".pdf";
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 60000);
    select({ preview, digest });
  }

  async function submit(approve: boolean) {
    setBusy(true);
    setError("");
    try {
      if (approve && selection) {
        await api(path + "/approve", selection);
        refresh();
      } else {
        await preview();
      }
    } catch (e) {
      setError(String(e));
      select(undefined);
    } finally {
      setBusy(false);
    }
  }

  if (current) return (
    <a href={"/api/" + path + "/approved/" + current.preview_id} download>
      Download approved PDF
    </a>
  );

  return (
    <article className="space-y-3">
      <p>Plain-text PDF only. Formatting changes. No comments or Word metadata.</p>
      {reason ? <p>{reason}</p> : (
        <label>
          <input type="checkbox" checked={accept} disabled={busy}
            onChange={e => { setAccept(e.target.checked); select(undefined); }} />
          Accept all inline revisions, including earlier counsel’s edits, for this PDF.
        </label>
      )}
      <button disabled={busy || !!reason || !accept} onClick={() => submit(false)}>
        Download approval preview
      </button>
      {selection ? <p>Review the downloaded PDF. SHA-256: {selection.digest}</p> :
        <p>Approval requires a verified preview. No current approved download.</p>}
      <button disabled={busy || !!reason || !selection} onClick={() => submit(true)}>
        I reviewed this PDF · Approve for distribution
      </button>
      {error && <p role="alert">{error}</p>}
    </article>
  );
}

export function Approval({ data, open, id, refresh }: Props & { open: (b: Blocker) => void }) {
  return (
    <section className="space-y-3">
      <h2>Distribution checklist</h2>
      <p>Canonical {data.version} · {data.status.replaceAll("_", " ")}</p>
      <p>
        Document changes, new sources, changed decisions, OCR reviews and editor branches
        invalidate approval. Review exports are never distribution copies.
      </p>
      <Controls key={data.fingerprint} data={data} id={id} refresh={refresh} />
      {data.blockers.map((b, index) => (
        <article key={index}>
          <button className="link" onClick={() => open(b)}>
            {b.reason.replaceAll("_", " ")} ↗
          </button>
          <p>{b.message}</p>
        </article>
      ))}
      {data.history.map((r) => (
        <article key={r.preview_id}>
          <strong>{r.status} · {new Date(r.approved_at).toLocaleString()}</strong>
          <p>Lead {r.principal} · version {r.version_id}</p>
          <small>SHA-256 {r.digest}</small>
        </article>
      ))}
    </section>
  );
}
