import { useState } from "react";
import type {
  DocumentVersion,
  ClauseReviewItem,
} from "../../packages/contracts/ts/contracts";
import { api } from "./api";

type Change = {
  anchor: string;
  original: string;
  proposed: string;
  current?: string;
};
type Comparison = {
  warnings: string[];
  changes: Change[];
  head: string;
  base: string;
  dependencies: string;
  reconcilable: boolean;
  native_safe: boolean;
};
type Version = DocumentVersion & {
  origin: string;
  decision?: string;
  source_substitution?: {
    reason: string;
    original: { filename: string; sha256: string; byte_size: number };
    readable_copy: { filename: string; sha256: string; byte_size: number };
  };
};
type Decision = Change & {
  operation?: string;
  resolves?: string;
  message?: string;
  action?: string;
  head?: string;
};
export type History = {
  head: string;
  versions: Version[];
  dependencies: string;
  reviews: Decision[];
  editor?: { status: number; updated_at: string } | null;
};

function Diff({ change }: { change: Change }) {
  return (
    <article>
      <small>{change.anchor}</small>
      <b>Base</b>
      <p>{change.original}</p>
      <b>Current</b>
      <p>{change.current ?? "Missing or moved"}</p>
      <b>Proposed</b>
      <p>{change.proposed}</p>
    </article>
  );
}

export function ReviewHistory({
  history,
  role,
  author,
  version,
  choose,
  refresh,
  clauses,
}: {
  history: History;
  role?: string;
  author: string;
  version: string;
  choose: (v: string) => void;
  refresh: () => void;
  clauses: ClauseReviewItem[];
}) {
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const readOnly = role === "viewer";
  const [comparison, compare] = useState<Comparison>();
  const [anchor, select] = useState("");
  const [dependencies, snapshot] = useState(history.dependencies);
  const [resolves, resolve] = useState<string>();
  const current = history.versions.find((v) => v.id === version);
  const doc = "documents/" + current?.document_id;
  const clause = clauses.find((c) => c.anchor.id === anchor);
  const conflicts = history.reviews.filter(
    (r) =>
      r.operation && !history.reviews.some((x) => x.resolves === r.operation),
  );

  async function action(job: () => Promise<unknown>) {
    setBusy(true);
    setError("");
    try {
      await job();
      choose("");
      refresh();
    } catch (e) {
      setError(String(e));
      refresh();
    } finally {
      setBusy(false);
    }
  }
  function decide(actionName: string) {
    return action(() =>
      api("branches/" + version, {
        action: actionName,
        head: comparison?.head,
        author,
        dependencies: comparison?.dependencies,
      }),
    );
  }
  return (
    <div className="space-y-3">
      <h2>Document history</h2>
      {history.editor && (
        <p role="status">
          Editor ·{" "}
          {(
            {
              1: "Session open or waiting for save",
              2: "Saved",
              3: "Save failed",
              4: "Closed without changes",
              6: "Force-saved",
              7: "Force save failed",
            } as Record<number, string>
          )[history.editor.status] ?? "Connecting"}
        </p>
      )}
      {history.versions
        .slice()
        .reverse()
        .map((v) => (
          <article key={v.id}>
            <button
              aria-pressed={v.id === version}
              onClick={() => choose(v.id === history.head ? "" : v.id)}
            >
              v{v.version_num} · {v.origin}{" "}
              {v.id === history.head
                ? "· Canonical"
                : (v.decision ??
                  (v.origin === "onlyoffice" ? "· Pending" : ""))}
            </button>
            <small>{new Date(v.created_at).toLocaleString()}</small>
            {v.source_substitution && (
              <small>
                Indexed from approved static copy of active PDF · original
                SHA-256 {v.source_substitution.original.sha256.slice(0, 12)}…
              </small>
            )}
            <a href={"/api/download/" + v.id} download>
              Download v{v.version_num}
            </a>
          </article>
        ))}
      <p>Reviewer · {author}</p>
      {error && <p role="alert">{error}</p>}
      {current?.origin === "onlyoffice" && (
        <>
          <button
            onClick={() =>
              api<Comparison>("branches/" + version)
                .then(compare)
                .catch((e) => setError(String(e)))
            }
          >
            Compare with canonical
          </button>
          {comparison && (
            <>
              <p>
                Human changes are not verified evidence. Check the native
                document for layout and fields.
              </p>
              {comparison.warnings.map((w) => (
                <p className="warning" key={w}>
                  {w}
                </p>
              ))}
              {comparison.changes.map((c, i) => (
                <Diff key={i} change={c} />
              ))}
              {role === "lead" && !current.decision && (
                <>
                  {comparison.head === comparison.base &&
                    comparison.native_safe && (
                      <button disabled={busy} onClick={() => decide("promote")}>
                        Promote native file
                      </button>
                    )}
                  {comparison.reconcilable ? (
                    <button disabled={busy} onClick={() => decide("reconcile")}>
                      Apply text only as tracked changes
                    </button>
                  ) : (
                    comparison.head !== comparison.base && (
                      <p>
                        Conflict: keep the current version or re-draft from
                        canonical.
                      </p>
                    )
                  )}
                  <button disabled={busy} onClick={() => decide("reject")}>
                    Reject branch
                  </button>
                </>
              )}
            </>
          )}
        </>
      )}
      {!readOnly &&
        conflicts.map((r) => (
          <article key={r.operation}>
            <strong>Conflict · {r.message}</strong>
            <Diff change={r} />
            <button
              disabled={busy}
              onClick={() =>
                action(() =>
                  api(doc + "/conflicts/" + r.operation + "/keep", {}),
                )
              }
            >
              Keep current
            </button>
            {version === history.head && (
              <button
                onClick={() => {
                  select(r.anchor);
                  snapshot(history.dependencies);
                  resolve(r.operation);
                }}
              >
                Re-draft clause
              </button>
            )}
          </article>
        ))}
      {!readOnly && version === history.head && clauses.length > 0 && (
        <form
          key={anchor}
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            const data = new FormData(e.currentTarget);
            const payload = {
              operation_id: crypto.randomUUID(),
              base: version,
              dependencies,
              author,
              anchor,
              expected: data.get("expected"),
              replacement: data.get("replacement"),
              resolves,
            };
            void action(() => api(doc + "/edits", payload));
          }}
        >
          <h2>Counsel amendment</h2>
          <select
            className="w-full"
            required
            value={anchor}
            onChange={(e) => {
              select(e.target.value);
              snapshot(history.dependencies);
              resolve(undefined);
            }}
          >
            <option value="">Select a paragraph</option>
            {clauses.map(
              (c, i) =>
                c.accepted_text && (
                  <option key={c.anchor.id} value={c.anchor.id}>
                    ¶{i + 1} · {c.accepted_text.slice(0, 90)}
                  </option>
                ),
            )}
          </select>
          {clause && (
            <>
              <p>{clause.accepted_text}</p>
              <label>
                Exact passage
                <textarea
                  className="w-full"
                  required
                  name="expected"
                  defaultValue={clause.accepted_text}
                />
              </label>
              <label>
                Replacement
                <textarea
                  className="w-full"
                  name="replacement"
                  defaultValue={clause.accepted_text}
                />
              </label>
              <button disabled={busy}>Publish tracked amendment</button>
            </>
          )}
        </form>
      )}
    </div>
  );
}
