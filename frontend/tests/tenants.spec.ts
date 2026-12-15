import { test, expect } from "@playwright/test";

test("assigned matters, revoked links and active organization", async ({
  page,
}) => {
  test.skip(!process.env.TENANT_API, "Requires the local seeded API");
  const call = page.request;
  const id = crypto.randomUUID();
  async function matter(name: string, user: string) {
    const res = await call.post("/api/matters", {
      headers: { "X-Local-User": user },
      data: { name },
    });
    expect(res.status()).toBe(200);
    return (await res.json()).matter.id;
  }
  const allowed = await matter("Assigned " + id, "partner");
  await matter("Restricted " + id, "partner");
  await matter("Birch " + id, "birch");
  const counsel = await call.get("/api/me", {
    headers: { "X-Local-User": "counsel" },
  });
  const { principal } = await counsel.json();
  const route = `/api/admin/${allowed}/assignments/${principal}`;
  const grant = async (role: string) => {
    const res = await call.put(route + "?role=" + role, {
      headers: { "X-Local-User": "partner" },
    });
    expect(res.ok()).toBeTruthy();
  };
  await grant("contributor");
  await page.goto("/");
  await page.getByLabel("Local sign in").selectOption("counsel");
  await expect(page.getByText("Counsel · Alder")).toBeVisible();
  await expect(page.getByText("Assigned " + id)).toBeVisible();
  await expect(page.getByText("Restricted " + id)).toHaveCount(0);
  await expect(page.getByText("Birch " + id)).toHaveCount(0);
  await page.getByText("Assigned " + id).click();
  await expect(page.getByText("contributor", { exact: true })).toBeVisible();
  await grant("revoke");
  await page.reload();
  await expect(page.getByText("Assigned " + id)).toHaveCount(0);
  expect(
    (await call.get("/api/matters/" + allowed + "/inventory")).status(),
  ).toBe(404);
});
