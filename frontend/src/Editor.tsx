import { Component, useEffect, useId, useRef, useState, type ReactNode } from "react";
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

class EditorBoundary extends Component<
  { close: () => void; children: ReactNode },
  { crashed: boolean }
> {
  state = { crashed: false };
  static getDerivedStateFromError() {
    return { crashed: true };
  }
  render() {
    if (this.state.crashed) {
      return (
        <div role="alert">
          ONLYOFFICE encountered a rendering error.{" "}
          <button onClick={this.props.close}>Return to review</button>
        </div>
      );
    }
    return this.props.children;
  }
}

function EditorView({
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
  const hostRef = useRef<HTMLDivElement>(null);
  const mountId = "office-" + useId().replace(/[^a-zA-Z0-9_-]/g, "");

  useEffect(() => {
    let stopped = false;
    let instance: EditorInstance | undefined;
    const host = hostRef.current;
    if (!host) return;
    // ONLYOFFICE replaces the target element with an iframe via replaceChild.
    // Keep it inside an unmanaged host so React never reconciles replaced nodes.
    host.replaceChildren();
    const target = document.createElement("div");
    target.id = mountId;
    target.className = "h-full w-full";
    host.append(target);

    async function open() {
      const { config, document_server_url, token } =
        await api<EditorConfigResponse>("editor/config", session);
      if (stopped) return;
      await loadOffice(document_server_url);
      if (!stopped)
        instance = new window.DocsAPI!.DocEditor(mountId, {
          ...config,
          width: "100%",
          height: "100%",
          token,
          events: {
            onDocumentReady: () => {
              if (!stopped) setStatus("ready");
            },
            onError: (ev?: { data?: { errorDescription?: string } }) => {
              if (!stopped) {
                setDetail(
                  ev?.data?.errorDescription?.replace(/<[^>]+>/g, " ") || "",
                );
                setStatus("error");
              }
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
      try {
        instance?.destroyEditor();
      } catch {
        // Ignore cleanup errors if the iframe already detached.
      }
      host.replaceChildren();
    };
  }, [session, mountId]);

  return (
    <div className="relative h-[75vh] min-h-[75vh] w-full bg-white">
      {status === "loading" && (
        <div className="absolute top-0 left-0 right-0 z-10 pointer-events-none" role="status">
          Opening ONLYOFFICE…
        </div>
      )}
      {status === "error" && (
        <div className="relative z-10" role="alert">
          ONLYOFFICE unavailable.{detail ? " " + detail : ""}{" "}
          <button onClick={close}>Return to review</button>
        </div>
      )}
      <div ref={hostRef} className="h-full min-h-[75vh] w-full" />
    </div>
  );
}

export function Editor({
  session,
  close,
}: {
  session: OfficeSession;
  close: () => void;
}) {
  return (
    <EditorBoundary close={close}>
      <EditorView session={session} close={close} />
    </EditorBoundary>
  );
}
