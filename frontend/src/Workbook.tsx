import { useEffect, useState } from "react";
import type * as C from "../../packages/contracts/ts/contracts";
import { api } from "./api";

export type Cell = {
  sheet: string; cell_ref: string; value: string | number | null;
  formula: string | null; number_format: string; editable: boolean; reason: string;
};
type SourceOption = { span_id: string; version_id: string; filename: string; page: number; text: string };
type CitationRecord = { span_id: string; verbatim_quote: string; filename: string; version: string };
type Snapshot = {
  document_id: string; version_id: string; version_num: number;
  cells: Cell[]; sources: SourceOption[]; citations: CitationRecord[];
  input?: { sheet: string; cell_ref: string; expected_old_value: number | null; new_value: number };
};
type Preview = {
  sheet: string; cell_ref: string; old_value: string | null; new_value: string; number_format: string;
  dependents: {
    sheet: string; cell_ref: string; formula: string;
    old_value: string | null; new_value: string; number_format: string;
  }[];
};
export type WorkbookOp = {
  document_id: string; version_id: string; sheet: string; cell_ref: string;
  expected_old_value: number | null; new_value: number;
  citations: { span_id: string; verbatim_quote: string; citation_kind: "VERBATIM" }[];
};

export function WorkbookEditor({
  review, editable, locked, pinned, jump, apply,
}: {
  review: C.DocumentReviewResponse; editable: boolean; locked: boolean; pinned: boolean;
  jump: (span: string, quote?: string, version?: string) => void;
  apply: (op: WorkbookOp) => Promise<void>;
}) {
  const [snap, setSnap] = useState<Snapshot>();
  const [cellKey, setCellKey] = useState("");
  const [replacement, setReplacement] = useState("");
  const [spanId, setSpanId] = useState("");
  const [preview, setPreview] = useState<Preview>();
  const [error, setError] = useState("");
  const [checking, setChecking] = useState(false);

  const path = `documents/${review.document.id}/versions/${review.version.id}/workbook`;
  useEffect(() => {
    setSnap(undefined); setPreview(undefined); setError("");
    const ctrl = new AbortController();
    api<Snapshot>(path, undefined, ctrl.signal)
      .then((data) => {
        setSnap(data);
        const first = data.cells.find((c) => c.editable);
        setCellKey(first ? `${first.sheet}!${first.cell_ref}` : "");
        setSpanId(data.sources[0]?.span_id ?? "");
      })
      .catch((err) => { if (!ctrl.signal.aborted) setError(String(err)); });
    return () => ctrl.abort();
  }, [path]);

  const editableCells = snap?.cells.filter((c) => c.editable) ?? [];
  const selected = editableCells.find((c) => `${c.sheet}!${c.cell_ref}` === cellKey);
  const chosen = snap?.sources.find((s) => s.span_id === spanId);

  function buildOp(): WorkbookOp | null {
    const parsed = Number(replacement);
    if (!snap || !selected || !chosen || !replacement.trim() || !Number.isFinite(parsed)) return null;
    const oldVal = selected.value === null || selected.value === "" ? null : Number(selected.value);
    return {
      document_id: snap.document_id, version_id: snap.version_id,
      sheet: selected.sheet, cell_ref: selected.cell_ref,
      expected_old_value: oldVal, new_value: parsed,
      citations: [{ span_id: chosen.span_id, verbatim_quote: chosen.text, citation_kind: "VERBATIM" }],
    };
  }

  async function runPreview() {
    const op = buildOp();
    if (!op) return setError("Choose an editable cell, numeric replacement and PDF citation.");
    setChecking(true); setError(""); setPreview(undefined);
    try { setPreview(await api<Preview>(path + "/preview", op)); }
    catch (err) { setError(String(err)); }
    finally { setChecking(false); }
  }

  return (
    <div className="paper">
      <small>Workbook review · Version {review.version.version_num}</small>
      <h1>{review.document.filename}</h1>
      {review.document.role === "source_xlsx" && <p>Source workbooks are immutable. Only target drafts can be edited.</p>}
      {pinned && <p>Viewing a historical version. Return to canonical to edit inputs.</p>}
      {error && <p role="alert">{error}</p>}
      {snap?.input && (
        <article>
          <strong>Applied input change</strong>
          <p>{snap.input.sheet}!{snap.input.cell_ref}: {snap.input.expected_old_value ?? "blank"} → {snap.input.new_value}</p>
          {snap.citations.map((c, i) => (
            <button className="link" key={c.span_id + i} onClick={() => jump(c.span_id, c.verbatim_quote, c.version)}>
              Source: {c.filename} · “{c.verbatim_quote}” ↗
            </button>
          ))}
        </article>
      )}
      {editable && !pinned && snap && (
        <article>
          <strong>Edit workbook input</strong>
          <small>Scoped numeric input only · Full review is Word-only</small>
          <label className="block">Sheet and cell
            <select aria-label="Workbook cell" className="mt-1 w-full" value={cellKey}
              disabled={locked || !editableCells.length}
              onChange={(e) => { setCellKey(e.target.value); setPreview(undefined); }}>
              {editableCells.map((c) => (
                <option key={`${c.sheet}!${c.cell_ref}`} value={`${c.sheet}!${c.cell_ref}`}>
                  {c.sheet}!{c.cell_ref} (current: {c.value ?? "blank"} · {c.number_format})
                </option>
              ))}
            </select>
          </label>
          {selected && <p>Current value: <b>{selected.value ?? "blank"}</b> · Format: <b>{selected.number_format}</b></p>}
          <label className="block">Replacement value
            <input aria-label="Replacement value" className="mt-1 w-full" type="number" step="any"
              disabled={locked || !selected} value={replacement} placeholder="Enter verified numeric value"
              onChange={(e) => { setReplacement(e.target.value); setPreview(undefined); }} />
          </label>
          <label className="block">Supporting PDF citation
            <select aria-label="Source citation" className="mt-1 w-full" value={spanId}
              disabled={locked || !snap.sources.length}
              onChange={(e) => { setSpanId(e.target.value); setPreview(undefined); }}>
              {!snap.sources.length && <option value="">No source PDF spans indexed</option>}
              {snap.sources.map((s) => (
                <option key={s.span_id} value={s.span_id}>{s.filename} (p.{s.page}): {s.text.slice(0, 90)}</option>
              ))}
            </select>
          </label>
          <header>
            <button disabled={locked || checking || !selected || !chosen} onClick={runPreview}>
              {checking ? "Checking…" : "Preview change"}
            </button>
            <button className="primary" disabled={locked || checking || !buildOp()}
              onClick={() => { const op = buildOp(); if (op) void apply(op); }}>
              Apply input change
            </button>
          </header>
          {preview && (
            <div role="status">
              <strong>Computed preview</strong>
              <p>{preview.sheet}!{preview.cell_ref}: {preview.old_value ?? "blank"} → {preview.new_value} ({preview.number_format})</p>
              {preview.dependents.map((d) => (
                <p key={`${d.sheet}!${d.cell_ref}`}>
                  {d.sheet}!{d.cell_ref} ({d.formula}): {d.old_value ?? "uncached"} → <b>{d.new_value}</b> ({d.number_format})
                </p>
              ))}
            </div>
          )}
        </article>
      )}
      {snap && (
        <article>
          <strong>Worksheet cells</strong>
          <table className="w-full text-sm">
            <thead>
              <tr><th className="text-left">Cell</th><th className="text-left">Value</th><th className="text-left">Formula</th><th className="text-left">Format</th><th className="text-left">State</th></tr>
            </thead>
            <tbody>
              {snap.cells.map((c) => (
                <tr key={`${c.sheet}!${c.cell_ref}`}>
                  <td>{c.sheet}!{c.cell_ref}</td><td>{c.value ?? ""}</td>
                  <td>{c.formula ?? ""}</td><td>{c.number_format}</td>
                  <td>{c.editable ? "Editable" : c.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </article>
      )}
    </div>
  );
}
