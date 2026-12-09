import { ORG_ID, expect, members, mockApi, orgs, overflowsHorizontally, readyReport, signIn, test } from "./fixtures";

const O = `/api/v1/orgs/${ORG_ID}`;
const empty = { body: { items: [], next_cursor: null } };

test.describe("administration screens", () => {
  test("members: admins edit roles; the table never makes the page scroll sideways", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    api.on(`PATCH ${O}/members/m-2`, { body: { ...members[1], role: "manager" } });
    await page.goto("/members");

    await expect(page.getByTestId("members-list")).toBeVisible();
    await page.getByLabel("Role for Bob With A Rather Long Display Name").selectOption("manager");
    await expect(page.getByText("is now Manager.")).toBeVisible();
    expect(api.bodies.get(`PATCH ${O}/members/m-2`)?.[0]).toEqual({ role: "manager" });
    expect(await overflowsHorizontally(page)).toBe(false);
    await page.screenshot({ path: test.info().outputPath("members.png"), fullPage: true });
  });

  test("invitations: link shown once, copyable, and the layout holds on small screens", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    const token = "Z".repeat(43);
    api.on(`GET ${O}/invitations`, empty);
    api.on(`POST ${O}/invitations`, {
      status: 201,
      body: {
        id: "i-1", email: "pat@example.com", role: "viewer", department_id: null, status: "pending",
        created_at: "2026-01-01T00:00:00Z", expires_at: "2099-01-01T00:00:00Z", invited_by: "u-1",
        token, accept_url: `http://localhost:3000/invitations/accept#token=${token}`,
      },
    });
    await page.goto("/invitations");
    await page.getByLabel("Email").fill("pat@example.com");
    await page.getByLabel("Role").selectOption("viewer");
    await page.getByRole("button", { name: "Create invitation" }).click();
    await expect(page.getByTestId("invitation-created")).toContainText("shown once");
    await expect(page.getByLabel("Invitation link")).toHaveValue(new RegExp(`#token=${token}$`));
    expect(api.bodies.get(`POST ${O}/invitations`)?.[0]).toEqual({ email: "pat@example.com", role: "viewer", department_id: null });
    expect(await overflowsHorizontally(page)).toBe(false);
    await page.screenshot({ path: test.info().outputPath("invitations.png"), fullPage: true });
  });

  test("organization settings and profile", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    api.on(`GET ${O}`, { body: { id: ORG_ID, name: "Acme", slug: "acme", your_role: "owner", created_at: "2026-01-01T00:00:00Z" }, headers: { etag: '"v1"' } });
    api.on(`PATCH ${O}`, { body: { id: ORG_ID, name: "Acme Corp", slug: "acme", your_role: "owner", created_at: "2026-01-01T00:00:00Z" } });
    api.on("PATCH /api/v1/me", { body: { ...{ id: "u-1", email: "alice@example.com", email_verified: true, avatar_url: null }, display_name: "Alice B." } });

    await page.goto("/organization");
    await page.getByLabel("Organization name").fill("Acme Corp");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Saved.")).toBeVisible();
    expect(await overflowsHorizontally(page)).toBe(false);

    await page.goto("/profile");
    await page.getByLabel("Display name").fill("Alice B.");
    await page.getByRole("button", { name: "Save" }).click();
    await expect(page.getByText("Saved.")).toBeVisible();
    await page.screenshot({ path: test.info().outputPath("profile.png"), fullPage: true });
  });

  test("groups, departments and audit render and fit", async ({ page }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api);
    api.on(`GET ${O}/departments`, { body: { items: [{ id: "d-1", name: "Legal", created_at: "2026-01-01T00:00:00Z" }], next_cursor: null } });
    api.on(`GET ${O}/groups`, { body: { items: [{ id: "g-1", name: "Auditors", description: "", member_count: 0, created_at: "2026-01-01T00:00:00Z" }], next_cursor: null } });
    api.on(`GET ${O}/groups/g-1/members`, empty);
    api.on(`GET ${O}/audit-events`, {
      body: { items: [{ id: 3, action: "membership.updated", actor_user_id: "u-1", actor_display_name: "Alice Owner", target_type: "membership", target_id: "m-2", decision: "not_applicable", via_elevation: false, request_id: "0123456789abcdef0123456789abcdef", metadata: {}, created_at: "2026-01-02T10:00:00Z" }], next_cursor: null },
    });
    for (const [path, testId] of [["/departments", "departments-list"], ["/groups", "groups-list"], ["/audit", "audit-table"]] as const) {
      await page.goto(path);
      await expect(page.getByTestId(testId)).toBeVisible();
      expect(await overflowsHorizontally(page), `${path} overflows`).toBe(false);
    }
    await page.goto("/groups");
    await page.getByRole("button", { name: /Auditors/ }).click();
    await expect(page.getByTestId("group-detail")).toContainText("No members in this group yet.");
  });

  test("plain members see read-only screens and no admin navigation", async ({ page, isMobile }) => {
    const api = await mockApi(page, { status: 200, body: readyReport });
    await signIn(page, api, [{ ...orgs.acme, role: "viewer" }]);
    api.on(`GET ${O}/members`, { body: { items: [{ membership_id: "m-2", user_id: "u-2", display_name: "Bob", avatar_url: null, role: "member", department_id: null }], next_cursor: null } });
    await page.goto("/members");
    await expect(page.getByText("Bob")).toBeVisible();
    await expect(page.getByRole("button", { name: /Suspend|Remove/ })).toHaveCount(0);
    await page.goto("/invitations");
    await expect(page.getByTestId("admin-required")).toBeVisible();
    await page.goto("/audit");
    await expect(page.getByTestId("admin-required")).toBeVisible();
    if (isMobile) await page.getByTestId("mobile-nav-trigger").click();
    const nav = isMobile ? page.getByTestId("mobile-nav") : page.getByTestId("sidebar");
    await expect(nav.getByRole("link", { name: "Invitations" })).toHaveCount(0);
  });
});
