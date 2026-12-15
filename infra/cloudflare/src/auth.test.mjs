import test from "node:test";
import assert from "node:assert/strict";
import { accessToken } from "./auth.ts";

test("accessToken prefers Cf-Access-Jwt-Assertion header over cookie", () => {
  const req = new Request("https://office-cand.example/cache/files/data/1/Editor.bin", {
    headers: {
      "Cf-Access-Jwt-Assertion": "hdr.jwt.token",
      Cookie: "foo=bar; CF_Authorization=cookie.jwt.token",
    },
  });
  assert.equal(accessToken(req), "hdr.jwt.token");
});

test("accessToken falls back to CF_Authorization cookie when header is omitted", () => {
  const req = new Request("https://office-cand.example/cache/files/data/1/Editor.bin", {
    headers: {
      Cookie: "CF_AppSession=abc; CF_Authorization=cookie.jwt.token; other=1",
    },
  });
  assert.equal(accessToken(req), "cookie.jwt.token");
});

test("accessToken returns empty string without header or CF_Authorization cookie", () => {
  const req = new Request("https://office-cand.example/cache/files/data/1/Editor.bin", {
    headers: { Cookie: "CF_AppSession=abc" },
  });
  assert.equal(accessToken(req), "");
});
