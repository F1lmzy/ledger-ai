import postgres from "postgres";

type Listener = {
  cursor: bigint;
  writer: WritableStreamDefaultWriter<Uint8Array>;
};
const encoder = new TextEncoder();

function deliver(
  group: Set<Listener>,
  listener: Listener,
  rows: postgres.Row[],
) {
  const { writer } = listener;
  if ((writer.desiredSize ?? 0) <= 0) {
    group.delete(listener);
    void writer.abort();
    return;
  }

  let chunk = "";
  for (const row of rows) {
    if (BigInt(row.id) <= listener.cursor) continue;
    chunk += `id: ${row.id}\nevent: ${row.event_type}\ndata: ${JSON.stringify(row)}\n\n`;
    listener.cursor = BigInt(row.id);
  }
  void writer
    .write(encoder.encode(chunk || ": keepalive\n\n"))
    .catch(() => group.delete(listener));
}

// Each run has a single poll loop. Reconnects can start at an older event id.
export class EventFanout {
  private listeners = new Map<string, Set<Listener>>();
  constructor(private db: Hyperdrive) {}

  subscribe(run: string, last: string) {
    if (!/^\d{1,19}$/.test(last)) return new Response(null, { status: 400 });
    const stream = new TransformStream<Uint8Array, Uint8Array>();
    const listener = {
      cursor: BigInt(last),
      writer: stream.writable.getWriter(),
    };
    const group = this.listeners.get(run) ?? new Set<Listener>();
    group.add(listener);
    listener.writer.closed.catch(() => group.delete(listener));
    if (!this.listeners.has(run)) {
      this.listeners.set(run, group);
      void this.pump(run, group).catch(() =>
        console.error("Event stream interrupted"),
      );
    }
    return new Response(stream.readable, {
      headers: {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache",
      },
    });
  }

  private async pump(run: string, group: Set<Listener>) {
    const sql = postgres(this.db.connectionString, { max: 1, prepare: false });
    try {
      while (group.size) {
        const cursors = [...group].map((x) => x.cursor);
        const start = cursors.reduce((a, b) => (a < b ? a : b));
        const rows =
          await sql`SELECT e.* FROM run_events e JOIN workflow_runs r ON r.workflow_id=e.workflow_id WHERE r.id=${run} AND e.id>${start.toString()} ORDER BY e.id LIMIT 100`;
        for (const listener of group) {
          if (listener.cursor < start) continue;
          deliver(group, listener, rows);
        }
        await new Promise((resolve) =>
          setTimeout(resolve, rows.length === 100 ? 50 : 1500),
        );
      }
    } finally {
      this.listeners.delete(run);
      for (const listener of group) void listener.writer.abort();
      await sql.end();
    }
  }
}
