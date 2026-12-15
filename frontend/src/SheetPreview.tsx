import { useEffect, useRef, useState } from "react";
import { Sheet } from "lucide-react";
import type { SpanDetailResponse, XlsxSpanLocator } from "../../packages/contracts/ts/contracts";
import { api } from "./api";
import type { Cell as WorkbookCell } from "./Workbook";

type Cell = Pick<WorkbookCell, "sheet" | "cell_ref" | "value" | "formula">;

function columnName(index: number) {
  let name = "";
  for (let n = index; n > 0; n = Math.floor((n - 1) / 26)) {
    name = String.fromCharCode(65 + ((n - 1) % 26)) + name;
  }
  return name;
}

function windowAround(index: number, radius: number, limit: number) {
  const start = Math.max(1, index - radius);
  const end = Math.min(limit, index + radius);
  return Array.from({ length: end - start + 1 }, (_, i) => start + i);
}

const normalize = (ref: string) => ref.replaceAll("$", "").toUpperCase();

function Grid({ cells, target }: { cells: Cell[]; target: string }) {
  const viewport = useRef<HTMLDivElement>(null);
  const active = useRef<HTMLTableCellElement>(null);
  const match = /^([A-Z]{1,3})([1-9]\d*)$/.exec(target);
  const byRef = new Map(cells.map(c => [normalize(c.cell_ref), c]));
  const focus = byRef.get(target);

  useEffect(() => {
    const frame = viewport.current;
    const cell = active.current;
    if (!frame || !cell) return;
    frame.scrollLeft = cell.offsetLeft - (frame.clientWidth - cell.offsetWidth) / 2;
    frame.scrollTop = cell.offsetTop - (frame.clientHeight - cell.offsetHeight) / 2;
  }, [target, cells]);

  if (!match || !focus) return <p role="alert">The cited cell is not in this worksheet preview.</p>;
  const col = [...match[1]].reduce((n, ch) => n * 26 + ch.charCodeAt(0) - 64, 0);
  const columns = windowAround(col, 5, 16384).map(columnName);
  const rows = windowAround(Number(match[2]), 7, 1048576);
  return (
    <div className="sheet-scroll" ref={viewport} tabIndex={0} aria-label="Worksheet around cited cell">
      <table aria-label={focus.sheet + " worksheet"}>
        <thead>
          <tr>
            <th />
            {columns.map(c => <th scope="col" key={c} className={c === match[1] ? "axis-hit" : ""}>{c}</th>)}
          </tr>
        </thead>
        <tbody>
          {rows.map(row => (
            <tr key={row}>
              <th scope="row" className={row === Number(match[2]) ? "axis-hit" : ""}>{row}</th>
              {columns.map(column => {
                const ref = column + row;
                const current = ref === target;
                const cell = byRef.get(ref);
                const value = cell?.value ?? cell?.formula ?? "";
                return (
                  <td key={ref} ref={current ? active : undefined} aria-current={current || undefined}
                    title={ref + ": " + (cell?.formula ?? value)}>
                    {String(value)}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function SheetPreview({ detail, locator }: {
  detail: SpanDetailResponse;
  locator: XlsxSpanLocator;
}) {
  const { document_id, span } = detail;
  const { sheet, cell_ref, formula, cached_value } = locator;
  const [cells, setCells] = useState<Cell[]>();
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  const ref = normalize(cell_ref);

  useEffect(() => {
    const ctrl = new AbortController();
    setError(false);
    setCells(undefined);
    const path = `documents/${document_id}/versions/${span.version_id}/workbook?sheet=${encodeURIComponent(sheet)}`;
    api<{ cells: Cell[]; version_id: string }>(path, undefined, ctrl.signal)
      .then(snapshot => {
        if (snapshot.version_id !== span.version_id) throw Error("Wrong version");
        if (!ctrl.signal.aborted) setCells(snapshot.cells.filter(c => c.sheet === sheet));
      })
      .catch(() => { if (!ctrl.signal.aborted) setError(true); });
    return () => ctrl.abort();
  }, [document_id, span.version_id, sheet, attempt]);

  const cell = cells?.find(c => normalize(c.cell_ref) === ref);
  const expression = formula || cell?.formula;
  return (
    <section className="sheet-preview">
      <header><Sheet size={17} /><b>{sheet}!{cell_ref}</b></header>
      <div className="formula-bar">
        <b>{String(cached_value ?? cell?.value ?? span.text)}</b>
        {expression && <code>{expression.startsWith("=") ? expression : "=" + expression}</code>}
      </div>
      {error ? (
        <p role="alert">Worksheet preview unavailable.
          <button onClick={() => retry(n => n + 1)}>Retry preview</button>
        </p>
      ) : cells ? <Grid cells={cells} target={ref} /> : <p role="status">Loading worksheet…</p>}
    </section>
  );
}
