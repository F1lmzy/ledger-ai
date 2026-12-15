import { useEffect, useState } from "react";
import { api } from "./api";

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
    async function load() {
      const result = await api<Checklist>("documents/" + id + "/readiness", undefined, ctrl.signal)
        .catch(() => undefined);
      if (!ctrl.signal.aborted) setData(result);
    }
    void load();
    const timer = watching ? setInterval(load, 5000) : undefined;
    return () => {
      ctrl.abort();
      clearInterval(timer);
    };
  }, [id, revision, watching]);
  return data;
}

export function Approval({ data, open }: { data: Checklist; open: (b: Blocker) => void }) {
  return (
    <section className="space-y-3">
      <h2>Distribution checklist</h2>
      <p>Canonical {data.version} · {data.status.replaceAll("_", " ")}</p>
      <p>
        Document changes, new sources, changed decisions, OCR reviews and editor branches
        invalidate approval. Review exports are never distribution copies.
      </p>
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
