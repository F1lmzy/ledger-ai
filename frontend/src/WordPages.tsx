import { useEffect, useRef, useState } from "react";
import { FileText, Minus, Plus } from "lucide-react";
import { renderAsync } from "docx-preview";
import type * as C from "../../packages/contracts/ts/contracts";

function normalize(text: string) {
  return text.replace(/\s+/g, " ").trim();
}

type Note = { text: string; anchor?: string };

function annotate(
  root: HTMLElement,
  clauses: C.ClauseReviewItem[],
  popover: HTMLElement,
  setNote: (note: Note) => void,
) {
  // Keep comment bodies out of the paragraph list and clause text matching.
  for (const ref of root.querySelectorAll(".docx-comment-ref")) {
    const content = ref.nextElementSibling;
    if (!content?.matches(".docx-comment-popover")) continue;
    const text = Array.from(content.children, (child) => child.textContent).join("\n");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "word-comment";
    button.setAttribute("aria-label", "Read comment");
    button.textContent = ref.textContent;
    button.popoverTargetElement = popover;
    button.onclick = () => setNote({
      text,
      anchor: button.closest<HTMLElement>("[data-clause-id]")?.dataset.clauseId,
    });
    content.remove();
    ref.replaceWith(button);
  }

  const pages = Array.from(root.querySelectorAll<HTMLElement>("section.docx"));
  pages.forEach((page, index) => {
    page.dataset.pageNumber = String(index + 1);
    const label = document.createElement("div");
    label.className = "word-page-number";
    label.textContent = `Page ${index + 1} of ${pages.length}`;
    page.appendChild(label);
  });

  const paragraphs = Array.from(
    root.querySelectorAll<HTMLElement>("section.docx > article p"),
  );
  if (!paragraphs.length || !clauses.length) return;

  const matches = new Map<number, C.ClauseReviewItem>();
  if (paragraphs.length === clauses.length) {
    clauses.forEach((clause, index) => matches.set(index, clause));
  } else {
    let cursor = 0;
    for (const clause of clauses) {
      const accepted = normalize(clause.accepted_text);
      const rejected = normalize(clause.rejected_text);
      let found = -1;
      for (let index = cursor; index < paragraphs.length; index++) {
        const text = normalize(paragraphs[index].textContent ?? "");
        if (!text) continue;
        if (
          (accepted && text === accepted) ||
          (rejected && text === rejected) ||
          (accepted && (text.includes(accepted) || accepted.includes(text)))
        ) {
          found = index;
          break;
        }
      }
      if (found < 0 && cursor < paragraphs.length) found = cursor;
      if (found < 0) continue;
      matches.set(found, clause);
      cursor = found + 1;
    }
  }

  for (const [index, clause] of matches) {
    const element = paragraphs[index];
    if (!element) continue;
    const edited =
      clause.has_agent_revisions ||
      clause.accepted_text !== clause.rejected_text;
    const commented = clause.comments.length > 0;
    const flagged = clause.linked_issue_ids.length > 0 || clause.has_prior_revisions;
    element.dataset.clauseId = clause.anchor.id;
    element.classList.add("word-clause");
    if (edited) element.classList.add("word-clause-edited");
    if (flagged) element.classList.add("word-clause-flagged");
    if (commented) element.classList.add("word-clause-commented");

    const marker = document.createElement("button");
    marker.type = "button";
    marker.className =
      "word-clause-marker" +
      (flagged ? " word-marker-flagged" : edited ? " word-marker-edited" : "");
    marker.setAttribute(
      "aria-label",
      `Review clause${clause.anchor.section_path ? ": " + clause.anchor.section_path : ""}`,
    );
    marker.title = clause.anchor.section_path
      ? `Review clause · ${clause.anchor.section_path}`
      : "Review clause";
    marker.textContent = flagged ? "!" : edited ? "±" : "i";
    marker.popoverTargetElement = popover;
    marker.onclick = () => {
      const comments = clause.comments.map((comment) => comment.text).filter(Boolean);
      const text = comments.join("\n\n") || clause.accepted_text || clause.rejected_text;
      setNote({ text, anchor: clause.anchor.id });
    };
    element.style.position = "relative";
    element.appendChild(marker);
  }
}

export function WordPages({
  review,
  onOpenClause,
}: {
  review: C.DocumentReviewResponse;
  onOpenClause?: (anchorId: string) => void;
}) {
  const noteRef = useRef<HTMLElement>(null);
  const [note, setNote] = useState<Note>();
  const anchor = note?.anchor;
  const bodyRef = useRef<HTMLDivElement>(null);
  const styleRef = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "ready" | "error">("loading");
  const [error, setError] = useState("");
  const [pages, setPages] = useState(0);
  const [scale, setScale] = useState(1);

  useEffect(() => {
    let stopped = false;
    const body = bodyRef.current;
    const style = styleRef.current;
    const popover = noteRef.current;
    if (!body || !style || !popover) return;
    popover.hidePopover();
    // renderAsync cannot be cancelled. Keep late writes in the old version's nodes.
    const bodyEl = document.createElement("div");
    const styleEl = document.createElement("div");
    setStatus("loading");
    setError("");
    setPages(0);
    body.replaceChildren(bodyEl);
    style.replaceChildren(styleEl);

    async function render(popover: HTMLElement) {
      if (!review.download_url) throw Error("No Word download URL for this version.");
      const response = await fetch(review.download_url);
      if (!response.ok) throw Error("Word document download failed (" + response.status + ")");
      const data = await response.arrayBuffer();
      if (stopped) return;
      // docx-preview paginates using the DOCX section/page-break data, page
      // sizes, margins, headers and footers rather than a reflowed HTML dump.
      await renderAsync(data, bodyEl, styleEl, {
        inWrapper: true,
        breakPages: true,
        ignoreWidth: false,
        ignoreHeight: false,
        ignoreFonts: false,
        renderHeaders: true,
        renderFooters: true,
        renderFootnotes: true,
        renderEndnotes: true,
        renderComments: true,
        renderChanges: true,
        ignoreLastRenderedPageBreak: false,
        experimental: false,
        useBase64URL: true,
        trimXmlDeclaration: true,
        debug: false,
        className: "docx",
        hideWrapperOnPrint: false,
      });
      if (stopped) return;
      annotate(bodyEl, review.clauses, popover, setNote);
      setPages(bodyEl.querySelectorAll("section.docx").length);
      setStatus("ready");
    }
    render(popover).catch((err) => {
      if (!stopped) {
        setError(String((err as Error)?.message || err));
        setStatus("error");
      }
    });
    return () => {
      stopped = true;
    };
  }, [review]);

  return (
    <section
      className="word-pages"
      aria-label="Word page view"
      data-word-status={status}
      data-word-pages={pages}
      style={{ ["--word-zoom" as string]: String(scale) }}
    >
      <header className="word-pages-toolbar">
        <strong><FileText size={16} /> Word page view</strong>
        <span>
          {status === "ready"
            ? `${pages} ${pages === 1 ? "page" : "pages"} · page-accurate layout`
            : status === "loading"
              ? "Rendering pages…"
              : "Page render unavailable"}
        </span>
        <div className="word-pages-actions">
          <button type="button" aria-label="Zoom out" disabled={scale <= 0.6}
            onClick={() => setScale((s) => Math.max(0.6, Number((s - 0.1).toFixed(2))))}>
            <Minus />
          </button>
          <span>{Math.round(scale * 100)}%</span>
          <button type="button" aria-label="Zoom in" disabled={scale >= 1.6}
            onClick={() => setScale((s) => Math.min(1.6, Number((s + 0.1).toFixed(2))))}>
            <Plus />
          </button>
        </div>
      </header>
      {status === "loading" && <p role="status">Rendering Word pages…</p>}
      {status === "error" && (
        <p role="alert">
          {error || "Document preview unavailable."}
          {review.download_url && (
            <> <a href={review.download_url} download={review.document.filename}>Download original</a></>
          )}
        </p>
      )}
      <aside ref={noteRef} popover="auto" className="word-note" aria-label="Page note">
        <header>
          <button type="button" onClick={() => noteRef.current?.hidePopover()}>
            Close
          </button>
          {anchor && onOpenClause && (
            <button type="button" onClick={() => onOpenClause(anchor)}>
              Review in text
            </button>
          )}
        </header>
        <p>{note?.text}</p>
      </aside>
      <div ref={styleRef} className="word-pages-styles" />
      <div
        ref={bodyRef}
        className="word-pages-body"
        style={{ zoom: scale } as React.CSSProperties}
      />
      {status === "ready" && (
        <span hidden data-word-rendered="true">Word page view ready</span>
      )}
    </section>
  );
}
