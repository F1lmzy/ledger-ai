import type * as C from "../../packages/contracts/ts/contracts";

export async function api<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
): Promise<T> {
  const response = await fetch("/api/" + path, {
    signal,
    ...(body === undefined
      ? {}
      : {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(
      typeof error?.detail === "string"
        ? error.detail
        : error?.message || "Request failed (" + response.status + ")",
    );
  }
  return response.json();
}

export async function upload(mid: string, file: File, target: boolean) {
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (
    !extension ||
    !(target ? ["docx", "xlsx"] : ["docx", "xlsx", "pdf"]).includes(extension)
  )
    throw Error("Unsupported file: " + file.name);
  const hash = await crypto.subtle.digest("SHA-256", await file.arrayBuffer());
  const sha256 = Array.from(new Uint8Array(hash), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
  const metadata = {
    filename: file.name,
    role: (target ? "target_" : "source_") + extension,
    sha256,
    byte_size: file.size,
  };
  const mime = file.type || "application/octet-stream";
  const base = "matters/" + mid;
  const ticket = await api<C.PresignedUploadResponse>(base + "/upload-url", {
    ...metadata,
    content_type: mime,
  });
  const put = await fetch(ticket.upload_url, {
    method: "PUT",
    body: file,
    headers: ticket.required_headers,
  });
  if (!put.ok) throw Error("Upload failed: " + file.name);
  return api<C.UploadDocumentResponse>(base + "/documents", {
    ...metadata,
    mime_type: mime,
    storage_uri: ticket.storage_uri,
  });
}

// Review citations contain only span IDs. Prefer the indexed version hint, then try inventory heads.
export async function lookup(
  id: string,
  docs: C.DocumentRecord[],
  hint?: unknown,
) {
  const versions = new Set([hint, ...docs.map((d) => d.head_version_id)]);
  for (const version of versions) {
    if (typeof version !== "string") continue;
    const res = await fetch(
      "/api/sources/" +
        encodeURIComponent(version) +
        "/spans/" +
        encodeURIComponent(id),
    );
    if (res.status === 404) continue;
    if (!res.ok) throw Error("Source unavailable (" + res.status + ")");
    return (await res.json()) as C.SpanDetailResponse;
  }
  throw Error("Citation not found in the available versions.");
}
