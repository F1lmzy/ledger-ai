import { useEffect, useMemo, useRef, useState } from "react";
import { Download, Edit3, RotateCcw, Save, X } from "lucide-react";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";

type PdfLine = {
  id: string;
  page: number;
  text: string;
  /** Viewport coordinates at scale 1 (top-left origin). */
  x: number;
  baseline: number;
  width: number;
  fontSize: number;
  rectTop: number;
  rectHeight: number;
  /** PDF user-space coordinates for drawing with pdf-lib. */
  pdfRect: { x: number; y: number; width: number; height: number };
  pdfBaseline: { x: number; y: number };
  family: "sans" | "serif" | "mono";
};

type PdfDocumentLike = {
  numPages: number;
  getPage(num: number): Promise<any>;
  destroy(): Promise<void>;
};

type Edit = { line: PdfLine; text: string };

function transformPoint(viewport: any, itemTransform: number[]) {
  // PDF.js Util.transform, implemented here so the editor does not depend on
  // an undocumented internal export path.
  const m1 = viewport.transform as number[];
  const m2 = itemTransform;
  const a = m1[0] * m2[0] + m1[2] * m2[1];
  const b = m1[1] * m2[0] + m1[3] * m2[1];
  const c = m1[0] * m2[2] + m1[2] * m2[3];
  const d = m1[1] * m2[2] + m1[3] * m2[3];
  const e = m1[0] * m2[4] + m1[2] * m2[5] + m1[4];
  const f = m1[1] * m2[4] + m1[3] * m2[5] + m1[5];
  return { a, b, c, d, e, f };
}

function fontFamily(name: string): PdfLine["family"] {
  const n = name.toLowerCase();
  if (/courier|mono|consol/.test(n)) return "mono";
  if (/times|serif|georgia|garamond|cambria/.test(n)) return "serif";
  return "sans";
}

function buildLines(
  pageNumber: number,
  content: any,
  page: any,
  vp1: any,
): PdfLine[] {
  const styles = content.styles ?? {};
  const raw = (content.items as any[])
    .filter((item) => typeof item.str === "string" && item.str.trim() && item.transform)
    .map((item) => {
      const t = transformPoint(vp1, item.transform);
      const size = Math.hypot(t.c, t.d) || item.height || 10;
      return {
        text: item.str as string,
        x: t.e,
        baseline: t.f,
        width: Math.max(item.width || item.str.length * size * 0.5, 1),
        fontSize: size,
        family: fontFamily(styles[item.fontName]?.fontFamily ?? item.fontName ?? ""),
      };
    });
  raw.sort((a, b) => a.baseline - b.baseline || a.x - b.x);

  const groups: Array<{
    baseline: number;
    fontSize: number;
    items: typeof raw;
  }> = [];
  for (const item of raw) {
    const line = groups.find(
      (g) =>
        Math.abs(g.baseline - item.baseline) <=
          Math.max(1.5, Math.min(g.fontSize, item.fontSize) * 0.35) &&
        Math.abs(g.fontSize - item.fontSize) <= Math.max(1, g.fontSize * 0.5),
    );
    if (line) line.items.push(item);
    else groups.push({ baseline: item.baseline, fontSize: item.fontSize, items: [item] });
  }
  groups.sort((a, b) => a.baseline - b.baseline);

  const canEdit = (page.rotate ?? 0) % 360 === 0;
  const lines: PdfLine[] = [];
  groups.forEach((group, index) => {
    const items = group.items.slice().sort((a, b) => a.x - b.x);
    let text = "";
    let previousEnd = -Infinity;
    for (const item of items) {
      const gap = item.x - previousEnd;
      if (
        text &&
        gap > item.fontSize * 0.18 &&
        !/\s$/.test(text) &&
        !/^\s/.test(item.text)
      ) {
        text += " ";
      }
      text += item.text;
      previousEnd = Math.max(previousEnd, item.x + item.width);
    }
    const left = Math.min(...items.map((i) => i.x));
    const right = Math.max(...items.map((i) => i.x + i.width));
    const width = Math.max(right - left, 1);
    const fontSize = items.reduce((sum, i) => sum + i.fontSize, 0) / items.length;
    const baseline = items.reduce((sum, i) => sum + i.baseline, 0) / items.length;
    const rectTop = baseline - fontSize * 1.05;
    const rectHeight = fontSize * 1.35;
    const rectBottom = rectTop + rectHeight;
    const [x1, y1] = vp1.convertToPdfPoint(left - 1, rectTop);
    const [x2, y2] = vp1.convertToPdfPoint(right + 1, rectBottom);
    const [bx, by] = vp1.convertToPdfPoint(left, baseline);
    lines.push({
      id: `p${pageNumber}-l${index}`,
      page: pageNumber,
      text: text.replace(/\s+/g, " ").trim(),
      x: left,
      baseline,
      width,
      fontSize,
      rectTop,
      rectHeight,
      pdfRect: {
        x: Math.min(x1, x2),
        y: Math.min(y1, y2),
        width: Math.abs(x2 - x1),
        height: Math.abs(y2 - y1),
      },
      pdfBaseline: { x: bx, y: by },
      family: items[0]?.family ?? "sans",
    });
  });
  return canEdit ? lines : [];
}

function PdfPage({
  pdf,
  num,
  scale,
  edits,
  onCommit,
}: {
  pdf: PdfDocumentLike;
  num: number;
  scale: number;
  edits: Record<string, Edit>;
  onCommit: (line: PdfLine, value: string) => void;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const [lines, setLines] = useState<PdfLine[]>([]);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [editing, setEditing] = useState<string>();
  const [draft, setDraft] = useState("");
  const [error, setError] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    let disposed = false;
    let renderTask: any;
    let pageProxy: any;
    async function draw() {
      const pdfjs = await import("pdfjs-dist");
      pdfjs.GlobalWorkerOptions.workerSrc = worker;
      pageProxy = await pdf.getPage(num);
      if (disposed) return;
      const vp1 = pageProxy.getViewport({ scale: 1 });
      const viewport = pageProxy.getViewport({ scale });
      const content = await pageProxy.getTextContent();
      if (disposed) return;
      const el = canvasRef.current;
      if (!el) return;
      el.width = Math.floor(viewport.width);
      el.height = Math.floor(viewport.height);
      setSize({ width: viewport.width, height: viewport.height });
      renderTask = pageProxy.render({ canvas: el, viewport });
      await renderTask.promise;
      if (disposed) return;
      setLines(buildLines(num, content, pageProxy, vp1));
    }
    draw().catch(() => {
      if (!disposed) setError(true);
    });
    return () => {
      disposed = true;
      try {
        renderTask?.cancel();
      } catch {
        // Render already completed.
      }
      try {
        pageProxy?.cleanup();
      } catch {
        // Page proxy already released.
      }
    };
  }, [pdf, num, scale]);

  useEffect(() => {
    if (editing) inputRef.current?.focus();
  }, [editing]);

  function start(line: PdfLine) {
    setEditing(line.id);
    setDraft(edits[line.id]?.text ?? line.text);
  }

  function commit(line: PdfLine) {
    onCommit(line, draft);
    setEditing(undefined);
  }

  return (
    <figure className="pdf-editor-page" data-page={num}>
      <figcaption>
        Page {num}
        <span>{lines.length ? `${lines.length} editable text lines` : "Rendered preview"}</span>
      </figcaption>
      {error ? (
        <p role="alert">Page {num} could not be rendered.</p>
      ) : (
        <div
          className="pdf-page-stage"
          style={{ width: size.width || undefined, height: size.height || undefined }}
        >
          <canvas ref={canvasRef} aria-label={`PDF page ${num}`} />
          <div className="pdf-text-layer">
            {lines.map((line) => {
              const edit = edits[line.id];
              const box = {
                left: line.x * scale,
                top: line.rectTop * scale,
                width: Math.max(line.width * scale, 18),
                height: line.rectHeight * scale,
                fontSize: line.fontSize * scale,
              };
              if (editing === line.id) {
                return (
                  <input
                    key={line.id}
                    ref={inputRef}
                    className="pdf-inline-input"
                    aria-label={`Edit text on page ${num}`}
                    value={draft}
                    style={box}
                    onChange={(event) => setDraft(event.target.value)}
                    onBlur={() => commit(line)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        commit(line);
                      } else if (event.key === "Escape") {
                        event.preventDefault();
                        setEditing(undefined);
                      }
                    }}
                  />
                );
              }
              if (edit) {
                return (
                  <div
                    key={line.id}
                    className="pdf-text-line pdf-text-edited"
                    role="button"
                    tabIndex={0}
                    title={`Edited: ${line.text} → ${edit.text}`}
                    style={box}
                    onClick={() => start(line)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") start(line);
                    }}
                  >
                    <span>{edit.text}</span>
                  </div>
                );
              }
              return (
                <div
                  key={line.id}
                  className="pdf-text-line"
                  role="button"
                  tabIndex={0}
                  aria-label={`Edit: ${line.text.slice(0, 80)}`}
                  title="Click to edit in place"
                  style={box}
                  onClick={() => start(line)}
                  onKeyDown={(event) => {
                    if (event.key === "Enter" || event.key === " ") start(line);
                  }}
                />
              );
            })}
          </div>
        </div>
      )}
      <span hidden data-lines={lines.length} />
    </figure>
  );
}

export function PdfEditor({
  url,
  filename,
  onSaveCopy,
}: {
  url?: string | null;
  filename: string;
  onSaveCopy?: (blob: Blob, filename: string) => Promise<void>;
}) {
  const [pdf, setPdf] = useState<PdfDocumentLike>();
  const [bytes, setBytes] = useState<Uint8Array>();
  const [error, setError] = useState("");
  const [edits, setEdits] = useState<Record<string, Edit>>({});
  const editsRef = useRef(edits);
  editsRef.current = edits;
  const [history, setHistory] = useState<Record<string, Edit>[]>([]);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [scale, setScale] = useState(1.25);

  useEffect(() => {
    let stopped = false;
    let task: any;
    setPdf(undefined);
    setBytes(undefined);
    setError("");
    setEdits({});
    setHistory([]);
    setStatus("");
    if (!url) {
      setError("No PDF preview URL is available for this version.");
      return;
    }

    async function load(source: string) {
      const response = await fetch(source);
      if (!response.ok) throw Error("PDF download failed");
      const data = new Uint8Array(await response.arrayBuffer());
      const pdfjs = await import("pdfjs-dist");
      pdfjs.GlobalWorkerOptions.workerSrc = worker;
      task = pdfjs.getDocument({ data: data.slice(), enableXfa: false });
      const document = await task.promise;
      if (stopped) {
        void document.destroy();
        return;
      }
      setBytes(data);
      setPdf(document as unknown as PdfDocumentLike);
    }
    load(url).catch((err) => {
      if (!stopped) setError(String(err?.message || err));
    });
    return () => {
      stopped = true;
      try {
        task?.destroy();
      } catch {
        // Loading task already destroyed.
      }
    };
  }, [url]);

  function commit(line: PdfLine, value: string) {
    const current = editsRef.current;
    const existing = current[line.id];
    let next: Record<string, Edit>;
    if (value === line.text) {
      if (!existing) return;
      next = { ...current };
      delete next[line.id];
    } else {
      if (existing?.text === value) return;
      next = { ...current, [line.id]: { line, text: value } };
    }
    editsRef.current = next;
    setHistory((stack) => [...stack, current]);
    setEdits(next);
  }

  function undo() {
    const previous = history[history.length - 1];
    if (!previous) return;
    editsRef.current = previous;
    setEdits(previous);
    setHistory((stack) => stack.slice(0, -1));
    setStatus("");
  }

  const editList = useMemo(() => Object.values(edits), [edits]);

  async function buildEditedPdf(): Promise<Blob> {
    if (!bytes) throw Error("PDF is still loading");
    const { PDFDocument, StandardFonts, rgb } = await import("pdf-lib");
    const doc = await PDFDocument.load(bytes, { ignoreEncryption: false });
    const fonts = {
      sans: await doc.embedFont(StandardFonts.Helvetica),
      serif: await doc.embedFont(StandardFonts.TimesRoman),
      mono: await doc.embedFont(StandardFonts.Courier),
    };
    for (const { line, text } of editList) {
      const page = doc.getPage(line.page - 1);
      // Cover the original line with a white patch, then draw the replacement
      // text at the same baseline, shrinking only if it would overflow the line.
      const pad = Math.max(line.fontSize * 0.12, 0.5);
      page.drawRectangle({
        x: line.pdfRect.x,
        y: line.pdfRect.y,
        width: line.pdfRect.width,
        height: line.pdfRect.height,
        color: rgb(1, 1, 1),
      });
      const font = fonts[line.family];
      const replacement = text.trim();
      if (!replacement) continue;
      // pdf-lib encodes text during measurement, before drawText runs.
      const supported = new Set(font.getCharacterSet());
      const unsupported = Array.from(replacement).find(
        (char) => !supported.has(char.codePointAt(0)!),
      );
      if (unsupported) {
        throw Error(
          `The PDF font cannot display “${unsupported}” on page ${line.page}. Replace it before saving.`,
        );
      }

      const width = font.widthOfTextAtSize(replacement, line.fontSize);
      const available = Math.max(line.pdfRect.width - pad, 1);
      const size = width > available
        ? Math.max(4, (line.fontSize * available) / width)
        : line.fontSize;
      page.drawText(replacement, {
        x: line.pdfBaseline.x,
        y: line.pdfBaseline.y,
        size,
        font,
        color: rgb(0, 0, 0),
      });
    }
    const output = await doc.save();
    const buffer = output.buffer.slice(
      output.byteOffset,
      output.byteOffset + output.byteLength,
    ) as ArrayBuffer;
    return new Blob([buffer], { type: "application/pdf" });
  }

  function editedName() {
    const base = filename.replace(/\.pdf$/i, "") || "document";
    return `${base}-edited.pdf`;
  }

  async function download() {
    setBusy(true);
    setError("");
    try {
      const blob = await buildEditedPdf();
      const href = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = href;
      anchor.download = editedName();
      anchor.click();
      setTimeout(() => URL.revokeObjectURL(href), 1000);
      setStatus("Edited PDF downloaded.");
    } catch (err) {
      setError(String((err as Error)?.message || err));
    } finally {
      setBusy(false);
    }
  }

  async function saveCopy() {
    if (!onSaveCopy) return;
    setBusy(true);
    setError("");
    try {
      const blob = await buildEditedPdf();
      await onSaveCopy(blob, editedName());
      setStatus("Edited copy saved to this matter.");
    } catch (err) {
      setError(String((err as Error)?.message || err));
    } finally {
      setBusy(false);
    }
  }

  const pages = useMemo(
    () => Array.from({ length: pdf?.numPages ?? 0 }, (_, index) => index + 1),
    [pdf],
  );

  return (
    <section className="pdf-editor" aria-label="PDF in-place editor">
      <header className="pdf-editor-toolbar">
        <div>
          <strong><Edit3 size={16} /> PDF in-place editor</strong>
          <small>
            Click any line to edit it where it sits. Changes are applied when you save.
          </small>
        </div>
        <div className="pdf-editor-actions">
          <button type="button" aria-label="Zoom out" disabled={scale <= 0.75}
            onClick={() => setScale((s) => Math.max(0.75, Number((s - 0.25).toFixed(2))))}>−</button>
          <span>{Math.round(scale * 100)}%</span>
          <button type="button" aria-label="Zoom in" disabled={scale >= 2.5}
            onClick={() => setScale((s) => Math.min(2.5, Number((s + 0.25).toFixed(2))))}>+</button>
          <button type="button" disabled={!history.length || busy} onClick={undo}>
            <RotateCcw size={15} /> Undo
          </button>
          <button type="button" disabled={!editList.length || busy} onClick={download}>
            <Download size={15} /> Download edited PDF
          </button>
          {onSaveCopy && (
            <button type="button" className="primary" disabled={!editList.length || busy}
              onClick={() => void saveCopy()}>
              <Save size={15} /> Save edited copy
            </button>
          )}
        </div>
      </header>
      {editList.length > 0 && (
        <div className="pdf-edit-summary" role="status">
          <span>{editList.length} pending {editList.length === 1 ? "edit" : "edits"}:</span>
          {editList.slice(0, 4).map(({ line, text }) => (
            <span className="pdf-edit-chip" key={line.id}>
              p.{line.page}: “{line.text.slice(0, 24)}” → “{text.slice(0, 24)}”
              <button type="button" aria-label="Discard edit"
                onClick={() => commit(line, line.text)}><X size={12} /></button>
            </span>
          ))}
          {editList.length > 4 && <span>+{editList.length - 4} more</span>}
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {status && <p role="status">{status}</p>}
      {!pdf && !error && <p role="status">Loading PDF pages…</p>}
      <div className="pdf-pages">
        {pdf &&
          pages.map((num) => (
            <PdfPage
              key={`${num}-${scale}`}
              pdf={pdf}
              num={num}
              scale={scale}
              edits={edits}
              onCommit={commit}
            />
          ))}
      </div>
    </section>
  );
}
