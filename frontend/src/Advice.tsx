import { useEffect, useState } from "react";
import { api } from "./api";

export type Policy = {
  revision: number;
  text: "disabled" | "private" | "remote" | "replay";
  model: string;
  ocr: string;
};

type Report = {
  inputs?: { request: { instruction?: string }; policy?: Policy };
  advisory?: string;
};

export function Advice({ id }: { id: string }) {
  const [report, setReport] = useState<Report>();
  useEffect(() => {
    const controller = new AbortController();
    api<Report>("runs/" + id + "/report", undefined, controller.signal)
      .then(setReport)
      .catch(() => {});
    return () => controller.abort();
  }, [id]);
  const instruction = report?.inputs?.request.instruction;
  if (!instruction) return null;
  return (
    <article className="whitespace-pre-wrap break-words">
      <strong>Saved instruction · {report.inputs?.policy?.text}</strong>
      <p>{instruction}</p>
      {report.advisory && <p>Advisory only: {report.advisory}</p>}
    </article>
  );
}
