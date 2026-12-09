import { ORG_ID, expect, members, mockApi, orgs, profile, readyReport, signIn, test } from "./fixtures";

const TOKEN = "T".repeat(43);

test("signed-out visitors are sent to sign in, and back afterwards", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  api.on("GET /api/v1/me", { body: profile });
  api.on(`GET /api/v1/orgs/${ORG_ID}/members`, { body: { items: members, next_cursor: null } });
  api.on(`GET /api/v1/orgs/${ORG_ID}/departments`, { body: { items: [], next_cursor: null } });
  api.on("POST /api/v1/auth/dev/token", { body: { access_token: "e2e-token", token_type: "bearer", expires_in: 3600 } });
  api.on("GET /api/v1/me/organizations", { body: [orgs.acme] });

  await page.goto("/members");
  await expect(page).toHaveURL(/\/sign-in\?next=%2Fmembers$/);
  await expect(page.getByTestId("dev-auth-notice")).toBeVisible();
  await page.getByLabel("Email").fill("Alice@Example.com");
  await page.getByRole("button", { name: "Sign in" }).click();

  await expect(page).toHaveURL(/\/members$/);
  expect(api.bodies.get("POST /api/v1/auth/dev/token")?.[0]).toMatchObject({ email: "alice@example.com" });
  await expect(page.getByTestId("org-switcher")).toContainText("Acme");
});

test("an external ?next= is ignored", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  await page.goto("/sign-in?next=https%3A%2F%2Fevil.example%2F");
  await expect(page).toHaveURL("/");
});

test("sign out ends the session and protects routes again", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  await page.goto("/");
  await page.getByTestId("user-menu").click();
  await expect(page.getByTestId("signed-in-as")).toHaveText("alice@example.com");
  await page.getByTestId("sign-out").click();
  await expect(page).toHaveURL(/\/sign-in$/);
  expect(await page.evaluate(() => window.sessionStorage.getItem("nexus.dev-session"))).toBeNull();
  await page.goto("/members");
  await expect(page).toHaveURL(/\/sign-in\?next=%2Fmembers$/);
});

test("a rejected token ends the session instead of showing errors", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  api.on("GET /api/v1/me/organizations", { status: 401, body: { type: "nexus:errors/unauthenticated", status: 401 } });
  await page.goto("/");
  await expect(page).toHaveURL(/\/sign-in/);
});

test("a user without an organization is onboarded, then lands in the app", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api, []);
  api.on("POST /api/v1/orgs", { status: 201, body: { ...orgs.acme, name: "Initech", slug: "initech" } });
  await page.goto("/");
  await expect(page.getByTestId("no-organization")).toBeVisible();
  await page.getByLabel("Organization name").fill("Initech");
  await expect(page.getByLabel("URL name")).toHaveValue("initech");
  api.on("GET /api/v1/me/organizations", { body: [{ ...orgs.acme, name: "Initech", slug: "initech" }] });
  await page.getByRole("button", { name: "Create organization" }).click();
  expect(api.bodies.get("POST /api/v1/orgs")?.[0]).toEqual({ name: "Initech", slug: "initech" });
  await expect(page.getByTestId("org-switcher")).toContainText("Initech");
});

test("switching organizations changes what the screens load, and is remembered", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api, [orgs.acme, orgs.globex]);
  api.on(`GET /api/v1/orgs/${orgs.globex.id}/members`, {
    body: { items: [{ membership_id: "m-9", user_id: "u-1", display_name: "Alice Owner", avatar_url: null, role: "member", department_id: null }], next_cursor: null },
  });
  await page.goto("/members");
  await expect(page.getByTestId("org-switcher")).toContainText("Acme");
  await page.getByTestId("org-switcher").click();
  await page.getByTestId("org-option-globex").click();
  await expect(page.getByTestId("org-switcher")).toContainText("Globex");
  await expect.poll(() => api.calls.includes(`GET /api/v1/orgs/${orgs.globex.id}/members`)).toBe(true);
  // As a plain member there is no admin navigation.
  await expect(page.getByRole("link", { name: "Invitations" })).toHaveCount(0);
  await page.reload();
  await expect(page.getByTestId("org-switcher")).toContainText("Globex");
});

test("accepting an invitation: the token leaves the URL and a wrong account is told so", async ({ page }) => {
  const api = await mockApi(page, { status: 200, body: readyReport });
  await signIn(page, api);
  api.on("POST /api/v1/invitations/accept", {
    status: 403,
    body: { type: "nexus:errors/invitation-email-mismatch", status: 403, detail: "different address" },
  });
  await page.goto(`/invitations/accept#token=${TOKEN}`);
  await expect(page.getByTestId("accept-invitation")).toBeVisible();
  expect(new URL(page.url()).hash).toBe("");
  await page.getByTestId("accept-invitation").click();
  await expect(page.getByRole("heading", { name: "Wrong account" })).toBeVisible();
  expect(api.bodies.get("POST /api/v1/invitations/accept")?.[0]).toEqual({ token: TOKEN });

  // Success path for the right account. (A fresh load: a fragment-only change would not reload.)
  await page.goto("about:blank");
  api.on("POST /api/v1/invitations/accept", { body: { organization: { ...orgs.globex, role: "viewer" } } });
  await page.goto(`/invitations/accept#token=${TOKEN}`);
  await page.getByTestId("accept-invitation").click();
  await expect(page.getByRole("heading", { name: "Welcome to Globex" })).toBeVisible();
});

test("the email and password pages are honest in development mode", async ({ page }) => {
  await mockApi(page, { status: 200, body: readyReport });
  await page.goto("/reset-password");
  await expect(page.getByText("Development sign-in has no passwords to reset.")).toBeVisible();
  await page.goto("/verify-email");
  await expect(page.getByText("Development sign-in treats every address as verified.")).toBeVisible();
  expect(ORG_ID).toBeTruthy();
});
