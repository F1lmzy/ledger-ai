import { useEffect, useState } from "react";
import { api } from "./api";
import type { EditorConfigResponse } from "../../packages/contracts/ts/contracts";

type EditorInstance = { destroyEditor(): void };
declare global {
  interface Window {
    DocsAPI?: { DocEditor: new (id: string, config: object) => EditorInstance };
  }
}

let loading: Promise<void> | undefined;
function loadOffice(server: string) {
  const src = new URL(server, location.origin);
  if (!["http:", "https:"].includes(src.protocol))
    throw Error("Invalid editor server");
  src.pathname =
    src.pathname.replace(/\/$/, "") + "/web-apps/apps/api/documents/api.js";
  return (loading ??= new Promise<void>((resolve, reject) => {
    const script = document.createElement("script");
    script.src = src.href;
    script.onload = () => resolve();
    script.onerror = () => {
      loading = undefined;
      reject(Error("Editor unavailable"));
    };
    document.head.append(script);
  }));
}

export function Editor({
  document_id,
  version_id,
  close,
}: {
  document_id: string;
  version_id: string;
  close: () => void;
}) {
  const [error, setError] = useState(false);
  useEffect(() => {
    let stopped = false;
    let instance: EditorInstance | undefined;
    async function open() {
      const { config, document_server_url, token } =
        await api<EditorConfigResponse>("editor/config", {
          document_id,
          version_id,
          mode: "edit",
        });
      if (stopped) return;
      await loadOffice(document_server_url);
      if (!stopped)
        instance = new window.DocsAPI!.DocEditor("office", {
          ...config,
          token,
          events: { onError: () => setError(true) },
        });
    }
    open().catch(() => {
      if (!stopped) setError(true);
    });
    return () => {
      stopped = true;
      instance?.destroyEditor();
    };
  }, [document_id, version_id]);
  return (
    <div className="h-full bg-white">
      {error && (
        <div className="p-6">
          Branch editor unavailable.{" "}
          <button onClick={close}>Return to review</button>
        </div>
      )}
      <div id="office" />
    </div>
  );
}
