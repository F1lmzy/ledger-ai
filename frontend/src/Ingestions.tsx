import { useEffect, useRef, useState } from "react";
import { api } from "./api";

type Job = {
  token: string;
  filename: string;
  state: "queued" | "running" | "ready" | "failed";
  document_id?: string;
};

const unfinished = (job: Job) => job.state === "queued" || job.state === "running";

export function useIngestions(base: string, enabled: boolean, refresh: () => void) {
  const [jobs, setJobs] = useState<Job[]>([]);
  const [polling, setPolling] = useState(false);
  const [inventoryRevision, updateInventory] = useState(0);
  const published = useRef(0);
  const [unavailable, setUnavailable] = useState(false);
  const generation = useRef(0);
  const draft = useRef<string | undefined>(undefined);
  const outstanding = useRef(new Set<string>());
  const [selectedDraft, setSelectedDraft] = useState<string>();

  function track(token: string, filename: string, select: boolean) {
    generation.current++;
    if (select) draft.current = token;
    outstanding.current.add(token);
    setJobs((prev) => [...prev, { token, filename, state: "queued" }]);
    setPolling(true);
  }

  useEffect(() => {
    if (enabled) setPolling(true);
  }, [enabled]);

  useEffect(() => {
    if (!polling) return;
    const ctrl = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      const snapshot = generation.current;
      try {
        const rows = await api<Job[]>(base + "/ingestions", undefined, ctrl.signal);
        if (ctrl.signal.aborted) return;
        setUnavailable(false);
        // A receipt may arrive while an older snapshot is in flight.
        if (snapshot === generation.current) {
          const active = rows.filter(unfinished);
          const target = rows.find((j) => j.token === draft.current);
          if (target?.document_id) {
            draft.current = undefined;
            setSelectedDraft(target.document_id);
          }
          const done = outstanding.current.size > 0 && !active.length;
          const newlyReady = rows.filter(
            (j) => j.state === "ready" && outstanding.current.has(j.token),
          ).length;
          outstanding.current = new Set(active.map((j) => j.token));
          setJobs(rows);
          const before = published.current;
          published.current += newlyReady;
          if (done || target?.document_id) {
            published.current = 0;
            refresh();
          } else if (newlyReady && (before === 0 || Math.floor(before / 5) < Math.floor(published.current / 5))) {
            // Reveal the first publication promptly, then refresh only the file list in groups.
            updateInventory((n) => n + 1);
          }
          if (!active.length) {
            setPolling(false);
            return;
          }
        }
      } catch {
        if (ctrl.signal.aborted) return;
        setUnavailable(true);
      }
      timer = setTimeout(load, 4000);
    }
    void load();
    return () => {
      ctrl.abort();
      clearTimeout(timer);
    };
  }, [base, polling, refresh]);

  return {
    jobs, track, selectedDraft, unavailable, draft, inventoryRevision,
    processing: polling || jobs.some(unfinished),
  };
}

export function Ingestions({ jobs, unavailable }: { jobs: Job[]; unavailable: boolean }) {
  const failed = jobs.filter((j) => j.state === "failed");
  const queued = jobs.filter((j) => j.state === "queued").length;
  const running = jobs.filter((j) => j.state === "running").length;
  const ready = jobs.length - queued - running - failed.length;
  return (
    <>
      {unavailable && <header role="alert">Cannot check ingestion status. Retrying…</header>}
      {jobs.length > 0 && (
        <header role="status">
          Stored in the last 24 hours: {jobs.length} · Queued: {queued} · Processing: {running}
          {" "}· Ready: {ready} · Failed: {failed.length}
          {!!(queued + running) && " · Stored files continue processing if you leave."}
        </header>
      )}
      {failed.length > 0 && (
        <header role="alert">
          Could not index: {failed.map((j) => j.filename).join(", ")}. Check the files before uploading again.
        </header>
      )}
    </>
  );
}
