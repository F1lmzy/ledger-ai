import { useEffect, useRef, useState } from "react";
import type {
  PdfSpanLocator,
  SpanDetailResponse,
} from "../../packages/contracts/ts/contracts";
import { api } from "./api";
import { SheetPreview } from "./SheetPreview";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";

function Page({
  url,
  locator,
  num,
}: {
  url: string;
  locator: PdfSpanLocator;
  num: number;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [error, setError] = useState(false);
  useEffect(() => {
    let disposed = false;
    let task: import("pdfjs-dist").PDFDocumentLoadingTask | undefined;
    async function draw() {
      const pdf = await import("pdfjs-dist");
      if (disposed) return;
      pdf.GlobalWorkerOptions.workerSrc = worker;
      // Canvas only. Do not instantiate XFA or interactive annotation layers.
      task = pdf.getDocument({ url, enableXfa: false });
      const doc = await task.promise;
      const page = await doc.getPage(num);
      if (disposed) return;
      const viewport = page.getViewport({
        scale: Math.min(2, 2000 / Math.max(...page.view.map(Math.abs))),
      });
      const el = canvas.current!;
      el.width = viewport.width;
      el.height = viewport.height;
      await page.render({ canvas: el, viewport }).promise;
      if (disposed) return;
      const ctx = el.getContext("2d")!;
      ctx.fillStyle = "rgba(255,199,0,.38)";
      ctx.strokeStyle = "#c58300";
      for (const b of locator.bboxes.filter((b) => b.page === num)) {
        // Ingest uses top-left, unrotated media points. PDF.js applies crop and rotation.
        const [x, y] = viewport.convertToViewportPoint(
          b.x0,
          b.page_height - b.y0,
        );
        const [right, bottom] = viewport.convertToViewportPoint(
          b.x1,
          b.page_height - b.y1,
        );
        ctx.fillRect(x, y, right - x, bottom - y);
        ctx.strokeRect(x, y, right - x, bottom - y);
      }
      el.dataset.rendered = "true";
    }
    draw().catch(() => {
      if (!disposed) setError(true);
    });
    return () => {
      disposed = true;
      void task?.destroy();
    };
  }, [locator, num, url]);
  return (
    <figure>
      <figcaption>Page {num}</figcaption>
      {error ? (
        <p role="alert">Preview unavailable. Open the original file.</p>
      ) : (
        <canvas ref={canvas} aria-label={"Page " + num} />
      )}
    </figure>
  );
}

type CrossCheck = {
  status: "match" | "mismatch";
  text: string;
  model: string;
  at?: string;
};

type Reading = {
  human: "pending" | "confirmed" | "disputed";
  verified?: boolean;
  writable: boolean;
  correction?: string;
  fingerprint: string;
  at?: string;
  crosscheck?: CrossCheck | null;
};

type Props = {
  detail: SpanDetailResponse & { matched: boolean; quote?: string };
  refresh: () => void;
};

function Inspect({ detail, refresh }: Props) {
  const { span, crop_image_url: crop } = detail;
  const path = `sources/${span.version_id}/spans/${span.id}/reading`;
  const [state, setState] = useState<Reading>();
  const [correction, setCorrection] = useState("");
  const [error, setError] = useState("");
  const [ready, setReady] = useState(false);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const ctrl = new AbortController();
    api<Reading>(path, undefined, ctrl.signal).then(setState).catch(() => {
      if (!ctrl.signal.aborted) setError("Image review unavailable.");
    });
    return () => ctrl.abort();
  }, [path]);

  async function save(action: Reading["human"]) {
    setBusy(true);
    setError("");
    try {
      const result = await api<Reading>(path, {
        fingerprint: state?.fingerprint, previous: state?.at, action,
        correction: action === "disputed" ? correction.trim() || null : null,
      });
      setState(result);
      setCorrection("");
      refresh();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  async function crosscheck() {
    setBusy(true);
    setError("");
    try {
      const result = await api<Reading>(path + "/crosscheck", {
        fingerprint: state?.fingerprint,
      });
      setState(result);
      refresh();
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <article>
      <img src={crop!} alt="Scanned evidence crop" onLoad={() => setReady(true)}
        onError={() => setError("Crop unavailable. Open the original.")} />
      <small>OCR confidence: {span.confidence ?? "not supplied"} · Quote: {detail.matched ? "matched" : "unchecked"}</small>
      {state && (
        <p role="status">
          Image reading:{" "}
          {state.verified && state.human === "pending"
            ? "auto-verified (crosscheck match)"
            : state.human}
        </p>
      )}
      {state?.crosscheck && (
        <p>
          Cross-check ({state.crosscheck.model}): {state.crosscheck.status} — {state.crosscheck.text}
          {state.writable && state.crosscheck.status === "mismatch" && (
            <button type="button" onClick={() => setCorrection(state.crosscheck!.text)}>
              Use cross-check text
            </button>
          )}
        </p>
      )}
      {state?.correction && <p>Suggested correction: {state.correction}</p>}
      {error && <p role="alert">{error}</p>}
      {state?.writable && ready && (
        <fieldset disabled={busy}>
          <label>Suggested correction (optional)
            <input maxLength={1000} value={correction} onChange={(e) => setCorrection(e.target.value)} />
          </label>
          <button onClick={crosscheck}>Cross-check crop</button>
          <button disabled={!!correction.trim()} onClick={() => save("confirmed")}>Confirm transcript</button>
          <button onClick={() => save("disputed")}>Dispute reading</button>
        </fieldset>
      )}
    </article>
  );
}

function HighlightedExcerpt({ text, quote }: { text: string; quote?: string }) {
  const [expanded, setExpanded] = useState(false);
  const q = quote?.trim();
  if (!q) {
    return (
      <blockquote>
        {!expanded && text.length > 900 ? text.slice(0, 900) + "…" : text}
        {text.length > 900 && (
          <div>
            <button type="button" className="link" onClick={() => setExpanded(!expanded)}>
              {expanded ? "Show less" : "Show full passage"}
            </button>
          </div>
        )}
      </blockquote>
    );
  }
  const idx = text.toLowerCase().indexOf(q.toLowerCase());
  if (idx === -1) {
    return (
      <blockquote>
        <p className="resolved-line">
          <strong>Resolved line:</strong> <mark className="quote-hit">“{q}”</mark>
        </p>
        {!expanded && text.length > 700 ? text.slice(0, 700) + "…" : text}
        {text.length > 700 && (
          <div>
            <button type="button" className="link" onClick={() => setExpanded(!expanded)}>
              {expanded ? "Show less" : "Show full passage"}
            </button>
          </div>
        )}
      </blockquote>
    );
  }
  const pad = expanded ? text.length : 260;
  const start = Math.max(0, idx - pad);
  const end = Math.min(text.length, idx + q.length + pad);
  const before = text.slice(start, idx);
  const hit = text.slice(idx, idx + q.length);
  const after = text.slice(idx + q.length, end);
  return (
    <blockquote className="whitespace-pre-wrap">
      {start > 0 && "…"}
      {before}
      <mark className="quote-hit">{hit}</mark>
      {after}
      {end < text.length && "…"}
      {(start > 0 || end < text.length) && (
        <div>
          <button type="button" className="link" onClick={() => setExpanded(!expanded)}>
            {expanded ? "Focus on matched line" : "Show full passage"}
          </button>
        </div>
      )}
    </blockquote>
  );
}

export function Source({ detail, refresh }: Props) {
  const { span, source_download_url: url, crop_image_url: crop, quote } = detail;
  const l = span.locator;
  const pdfLink = url && l.kind === "pdf" ? `${url}#page=${l.page}` : url;
  return (
    <section className="space-y-4">
      <h2>{detail.filename}</h2>
      {l.kind === "pdf" && (
        <p className="source-loc-banner">
          <strong>Page {l.page}</strong> · {span.extraction_mode === "native" ? "PDF text" : "OCR scan"}
          {pdfLink && (
            <>
              {" · "}
              <a href={pdfLink} target="_blank" rel="noreferrer">
                Open original PDF (p. {l.page}) ↗
              </a>
            </>
          )}
        </p>
      )}
      {l.kind === "xlsx" && (
        <>
          <SheetPreview detail={detail} locator={l} />
          {quote && !detail.matched && (
            <p className="warning">The quote did not match. Check the original cell before relying on it.</p>
          )}
        </>
      )}
      {l.kind === "docx" && (
        <p>
          {l.section_path} · ¶ {l.para_id}
        </p>
      )}
      {l.kind === "docx" && <small>Extraction: {span.extraction_mode}</small>}
      {l.kind !== "xlsx" && (
        <div className={quote ? "resolved-line-box" : undefined}>
          {quote && <small>Cited passage</small>}
          <HighlightedExcerpt text={span.text} quote={quote} />
        </div>
      )}
      {url && l.kind !== "pdf" && (
        <a href={url} target="_blank" rel="noreferrer">
          Open original ↗
        </a>
      )}
      {l.kind === "pdf" && (
        <>
          {!crop && (span.kind?.includes("ocr") || span.verified_against_image) && (
            <p>
              <small>
                {span.verified_against_image
                  ? "Verified against image"
                  : "Image verification pending"}
              </small>
            </p>
          )}
          {crop && <Inspect key={span.id} detail={detail} refresh={refresh} />}
          {url ? (
            Array.from(new Set([l.page, ...l.bboxes.map((b) => b.page)])).map(
              (n) => <Page key={n} num={n} locator={l} url={url} />,
            )
          ) : (
            <p>Page {l.page} · No PDF preview</p>
          )}
        </>
      )}
    </section>
  );
}
