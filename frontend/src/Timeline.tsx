import { useState, useEffect } from "react";
import type {
  EventType,
  RunEvent,
  RunResponse,
  WorkflowRun,
} from "../../packages/contracts/ts/contracts";
import { api } from "./api";

const types: EventType[] = [
  "run.started",
  "run.phase_changed",
  "document.ingested",
  "ocr.page_processed",
  "ledger.updated",
  "issue.logged",
  "issue.resolved",
  "edit.proposed",
  "edit.rejected",
  "edit.committed",
  "edit.conflict",
  "run.completed",
  "run.failed",
];

export function active(run: WorkflowRun | null) {
  return run && !["COMPLETED", "FAILED", "CANCELLED"].includes(run.status);
}

export function useTimeline(
  run: WorkflowRun | null,
  update: (run: WorkflowRun) => void,
  refresh: () => void,
) {
  const [events, setEvents] = useState<RunEvent[]>([]);
  const [message, setMessage] = useState("");
  const id = run?.id;
  useEffect(() => {
    setEvents([]);
    setMessage("");
    if (!id) return;
    let stopped = false;
    const stream = new EventSource("/api/runs/" + id + "/events");
    function finish() {
      stopped = true;
      stream.close();
      clearInterval(timer);
    }
    let syncing = false;
    async function sync() {
      if (syncing || stopped) return;
      syncing = true;
      try {
        const { run } = await api<RunResponse>("runs/" + id);
        if (stopped) return;
        update(run);
        if (!active(run)) {
          finish();
          setMessage("");
          refresh();
        }
      } catch {
        if (!stopped) setMessage("Status unavailable. Retrying…");
      } finally {
        syncing = false;
      }
    }
    const timer = setInterval(sync, 5000);
    function receive(event: MessageEvent) {
      let item: RunEvent;
      try {
        item = JSON.parse(event.data);
      } catch {
        setMessage("Invalid event");
        return;
      }
      setEvents((prev) =>
        prev.some((e) => e.id === item.id) ? prev : [item, ...prev],
      );
      if (item.event_type === "run.phase_changed") {
        const phase = (item.redacted_payload_json as Record<string, unknown> | undefined)?.phase;
        if (typeof phase === "string" && run) {
          update({ ...run, status: "RUNNING", current_phase: phase });
        }
      }
      if (["run.completed", "run.failed"].includes(item.event_type))
        void sync();
      else if (
        ["ledger.updated", "edit.committed", "issue.logged"].includes(
          item.event_type,
        )
      )
        refresh();
    }
    for (const type of types)
      stream.addEventListener(type, receive as EventListener);
    stream.onmessage = receive;
    stream.onopen = () => setMessage("");
    stream.onerror = () => {
      setMessage("Reconnecting…");
      void sync();
    };
    return finish;
  }, [id, update, refresh]);
  return { events, message };
}
