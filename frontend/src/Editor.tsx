import { useEffect, useState } from "react";
import { api } from "./api";
import type {
  EditorConfigRequest,
  EditorConfigResponse,
} from "../../packages/contracts/ts/contracts";

export type OfficeSession = Required<
  Pick<EditorConfigRequest, "document_id" | "version_id" | "mode">
>;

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
  session,
  close,
}: {
  session: OfficeSession;
  close: () => void;
}) {
  const [status, setStatus] = useState<"loading" | "ready" | "error">(
    "loading",
  );
  const [detail, setDetail] = useState("");
  useEffect(() => {
    let stopped = false;
    let instance: EditorInstance | undefined;
    async function open() {
      const { config, document_server_url, token } =
        await api<EditorConfigResponse>("editor/config", session);
      if (stopped) return;
      await loadOffice(document_server_url);
      if (!stopped)
        instance = new window.DocsAPI!.DocEditor("office", {
          ...config,
          width: "100%",
          height: "100%",
          token,
          events: {
            onDocumentReady: () => setStatus("ready"),
            onError: (ev?: { data?: { errorDescription?: string } }) => {
              setDetail(ev?.data?.errorDescription?.replace(/<[^>]+>/g, " ") || "");
              setStatus("error");
            },
          },
        });
    }
    open().catch((err) => {
      if (!stopped) {
        setDetail(String(err));
        setStatus("error");
      }
    });
    return () => {
      stopped = true;
      instance?.destroyEditor();
    };
  }, [session]);
  return (
    <div className="relative h-full min-h-[75vh] bg-white">
      {status === "loading" && (
        <div className="absolute top-0 z-10 pointer-events-none" role="status">
          Opening ONLYOFFICE…
        </div>
      )}
      {status === "error" && (
        <div role="alert">
          ONLYOFFICE unavailable.{detail ? " " + detail : ""}{" "}
          <button onClick={close}>Return to review</button>
        </div>
      )}
      <div id="office" className="h-full min-h-[75vh]" />
    </div>
  );
}
