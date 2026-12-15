export function accessToken(request: Request) {
  const header = request.headers.get("Cf-Access-Jwt-Assertion");
  if (header) return header;
  // Access bypass rules (e.g. ONLYOFFICE /cache/*) omit the header while keeping the browser cookie.
  const cookies = request.headers.get("Cookie") || "";
  for (const part of cookies.split(";")) {
    const idx = part.indexOf("=");
    if (idx > 0 && part.slice(0, idx).trim() === "CF_Authorization") {
      return part.slice(idx + 1).trim();
    }
  }
  return "";
}
