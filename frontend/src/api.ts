import type * as C from "../../packages/contracts/ts/contracts";

async function pause(ms: number, signal?: AbortSignal) {
  await new Promise<void>((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    signal?.addEventListener("abort", () => {
      clearTimeout(timer);
      reject(signal.reason);
    }, { once: true });
  });
}

export async function api<T>(
  path: string,
  body?: unknown,
  signal?: AbortSignal,
  retryTransient = body === undefined,
): Promise<T> {
  let response!: Response;
  for (let attempt = 0; attempt < (retryTransient ? 5 : 1); attempt++) {
    response = await fetch("/api/" + path, {
      signal,
      ...(body === undefined
        ? {}
        : {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(body),
          }),
    });
    if (!retryTransient || (response.status !== 429 && response.status !== 503) || attempt === 4) {
      break;
    }
    const after = Number(response.headers.get("Retry-After") || "0");
    await pause(Math.max(after * 1000, 1200 * (attempt + 1)), signal);
  }
  if (!response.ok) {
    const error = await response.json().catch(() => null);
    throw new Error(
      typeof error?.detail === "string"
        ? error.detail
        : error?.detail?.message || error?.message || "Request failed (" + response.status + ")",
    );
  }
  return response.json();
}

const SHA256_K = new Uint32Array([
  0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1,
  0x923f82a4, 0xab1c5ed5, 0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3,
  0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174, 0xe49b69c1, 0xefbe4786,
  0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
  0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147,
  0x06ca6351, 0x14292967, 0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13,
  0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85, 0xa2bfe8a1, 0xa81a664b,
  0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
  0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a,
  0x5b9cca4f, 0x682e6ff3, 0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208,
  0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);

export async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  if (globalThis.crypto?.subtle) {
    const hash = await globalThis.crypto.subtle.digest("SHA-256", buffer);
    return Array.from(new Uint8Array(hash), (b) =>
      b.toString(16).padStart(2, "0"),
    ).join("");
  }
  const src = new Uint8Array(buffer);
  const len = src.length;
  const paddedLen = (((len + 9 + 63) >> 6) << 6);
  const msg = new Uint8Array(paddedLen);
  msg.set(src);
  msg[len] = 0x80;
  const view = new DataView(msg.buffer);
  const bitLenHi = Math.floor(len / 0x20000000);
  const bitLenLo = (len << 3) >>> 0;
  view.setUint32(paddedLen - 8, bitLenHi, false);
  view.setUint32(paddedLen - 4, bitLenLo, false);

  let h0 = 0x6a09e667, h1 = 0xbb67ae85, h2 = 0x3c6ef372, h3 = 0xa54ff53a;
  let h4 = 0x510e527f, h5 = 0x9b05688c, h6 = 0x1f83d9ab, h7 = 0x5be0cd19;
  const w = new Uint32Array(64);
  for (let off = 0; off < paddedLen; off += 64) {
    for (let i = 0; i < 16; i++) w[i] = view.getUint32(off + i * 4, false);
    for (let i = 16; i < 64; i++) {
      const s0 = ((w[i - 15] >>> 7) | (w[i - 15] << 25)) ^ ((w[i - 15] >>> 18) | (w[i - 15] << 14)) ^ (w[i - 15] >>> 3);
      const s1 = ((w[i - 2] >>> 17) | (w[i - 2] << 15)) ^ ((w[i - 2] >>> 19) | (w[i - 2] << 13)) ^ (w[i - 2] >>> 10);
      w[i] = (w[i - 16] + s0 + w[i - 7] + s1) >>> 0;
    }
    let a = h0, b = h1, c = h2, d = h3, e = h4, f = h5, g = h6, h = h7;
    for (let i = 0; i < 64; i++) {
      const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
      const ch = (e & f) ^ (~e & g);
      const t1 = (h + S1 + ch + SHA256_K[i] + w[i]) >>> 0;
      const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
      const maj = (a & b) ^ (a & c) ^ (b & c);
      const t2 = (S0 + maj) >>> 0;
      h = g; g = f; f = e; e = (d + t1) >>> 0;
      d = c; c = b; b = a; a = (t1 + t2) >>> 0;
    }
    h0 = (h0 + a) >>> 0; h1 = (h1 + b) >>> 0; h2 = (h2 + c) >>> 0; h3 = (h3 + d) >>> 0;
    h4 = (h4 + e) >>> 0; h5 = (h5 + f) >>> 0; h6 = (h6 + g) >>> 0; h7 = (h7 + h) >>> 0;
  }
  return [h0, h1, h2, h3, h4, h5, h6, h7]
    .map((x) => x.toString(16).padStart(8, "0"))
    .join("");
}

export async function upload(mid: string, file: File, target: boolean) {
  const extension = file.name.split(".").pop()?.toLowerCase();
  if (
    !extension ||
    !(target ? ["docx", "xlsx"] : ["docx", "xlsx", "pdf"]).includes(extension)
  )
    throw Error("Unsupported file: " + file.name);
  const sha256 = await sha256Hex(await file.arrayBuffer());
  const metadata = {
    filename: file.name,
    role: (target ? "target_" : "source_") + extension,
    sha256,
    byte_size: file.size,
  };
  const mime = file.type || "application/octet-stream";
  const base = "matters/" + mid;
  const ticket = await api<C.PresignedUploadResponse>(
    base + "/upload-url",
    {
      ...metadata,
      content_type: mime,
    },
    undefined,
    true,
  );
  const headers = new Headers(ticket.required_headers);
  // Never add application headers to a presigned external storage URL.
  const internal = ticket.upload_url.startsWith("/api/uploads/");
  if (internal) headers.set("Prefer", "respond-async");
  for (let attempt = 0; ; attempt++) {
    const put = await fetch(ticket.upload_url, { method: "PUT", body: file, headers });
    if (internal && put.status === 202) {
      const accepted = await put.json();
      if (typeof accepted.token !== "string") throw Error("Invalid ingestion receipt");
      return { token: accepted.token as string };
    }
    if (put.ok) break;
    if (!internal || ![429, 503].includes(put.status) || attempt === 3) {
      throw Error("Upload failed: " + file.name);
    }
    const seconds = Number(put.headers.get("Retry-After") || 0);
    await pause(Math.max(seconds * 1000, 1200 * (attempt + 1)));
  }
  return api<C.UploadDocumentResponse>(
    base + "/documents",
    {
      ...metadata,
      mime_type: mime,
      storage_uri: ticket.storage_uri,
    },
    undefined,
    true,
  );
}

// Review citations contain only span IDs. Prefer the indexed version hint, then try inventory heads.
export async function lookup(
  id: string,
  docs: C.DocumentRecord[],
  hint?: unknown,
  quote?: string,
) {
  const versions = new Set([hint, ...docs.map((d) => d.head_version_id)]);
  for (const version of versions) {
    if (typeof version !== "string") continue;
    const path = "/api/sources/" + encodeURIComponent(version) + "/spans/" + encodeURIComponent(id);
    const res = await fetch(path + (quote ? "?quote=" + encodeURIComponent(quote) : ""));
    if (res.status === 404) continue;
    // Reconciling a formatted amount may not align with the literal cell text.
    // Only show the same pinned spreadsheet span, explicitly marked as unmatched.
    if (quote && res.status === 422) {
      const raw = await fetch(path);
      if (raw.ok) {
        const detail: C.SpanDetailResponse = await raw.json();
        if (detail.span.locator.kind === "xlsx") return { ...detail, matched: false };
      }
    }
    if (!res.ok) throw Error("Source unavailable (" + res.status + ")");
    const detail: C.SpanDetailResponse = await res.json();
    return { ...detail, matched: !!quote };
  }
  throw Error("Citation not found in the available versions.");
}
