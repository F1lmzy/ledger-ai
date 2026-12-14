import { useEffect, useRef, useState } from "react";
import type {
  PdfSpanLocator,
  SpanDetailResponse,
} from "../../packages/contracts/ts/contracts";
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
      task = pdf.getDocument({ url });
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

export function Source({ detail }: { detail: SpanDetailResponse }) {
  const { span, source_download_url: url, crop_image_url: crop } = detail;
  const l = span.locator;
  return (
    <section className="space-y-4">
      <h2>{detail.filename}</h2>
      {l.kind === "xlsx" && (
        <p>
          {l.sheet}!{l.cell_ref} · {l.formula} {l.cached_value}
        </p>
      )}
      {l.kind === "docx" && (
        <p>
          {l.section_path} · ¶ {l.para_id}
        </p>
      )}
      <small>Extraction: {span.extraction_mode}</small>
      <blockquote>{span.text}</blockquote>
      {url && (
        <a href={url} target="_blank" rel="noreferrer">
          Open original ↗
        </a>
      )}
      {l.kind === "pdf" && (
        <>
          {(crop ||
            span.kind.includes("ocr") ||
            span.verified_against_image) && (
            <p>
              <small>
                {span.verified_against_image
                  ? "Verified against image"
                  : "Image verification pending"}
              </small>
            </p>
          )}
          {crop && <img src={crop} alt="Scanned evidence crop" />}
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
