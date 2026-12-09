import { expect, test } from "./fixtures";

/**
 * Runs only with E2E_FULL_STACK=1 against the real API and PostgreSQL (docker compose).
 * Nothing is mocked: development sign-in, organizations, invitations and the audit log
 * all go through the real backend, including row-level security.
 */
const unique = () => Math.random().toString(36).slice(2, 10);

test("owner invites a colleague, who joins and is then managed by the owner", async ({ browser }) => {
  const id = unique();
  const ownerEmail = `owner-${id}@example.com`;
  const guestEmail = `guest-${id}@example.com`;
  const orgName = `Acme ${id}`;

  // --- the owner signs in, creates an organization and invites someone -------------
  const ownerContext = await browser.newContext();
  const owner = await ownerContext.newPage();
  await owner.goto("/members");
  await expect(owner).toHaveURL(/\/sign-in\?next=%2Fmembers$/);
  await owner.getByLabel("Email").fill(ownerEmail);
  await owner.getByRole("button", { name: "Sign in" }).click();

  await expect(owner.getByTestId("no-organization")).toBeVisible({ timeout: 20_000 });
  await owner.getByLabel("Organization name").fill(orgName);
  await owner.getByRole("button", { name: "Create organization" }).click();
  await expect(owner.getByTestId("org-switcher")).toContainText(orgName);

  await owner.goto("/invitations");
  await owner.getByLabel("Email").fill(guestEmail);
  await owner.getByLabel("Role").selectOption("manager");
  await owner.getByRole("button", { name: "Create invitation" }).click();
  const link = await owner.getByLabel("Invitation link").inputValue();
  expect(link).toMatch(/\/invitations\/accept#token=[A-Za-z0-9_-]{43}$/);
  await expect(owner.getByTestId("invitations-list")).toContainText(guestEmail);

  // --- the wrong person cannot use the link; the right one can -----------------------
  const strangerContext = await browser.newContext();
  const stranger = await strangerContext.newPage();
  await stranger.goto("/sign-in");
  await stranger.getByLabel("Email").fill(`stranger-${id}@example.com`);
  await stranger.getByRole("button", { name: "Sign in" }).click();
  await expect(stranger.getByTestId("no-organization")).toBeVisible({ timeout: 20_000 });
  await stranger.goto(new URL(link).pathname + new URL(link).hash);
  await stranger.getByTestId("accept-invitation").click();
  await expect(stranger.getByRole("heading", { name: "Wrong account" })).toBeVisible();

  const guestContext = await browser.newContext();
  const guest = await guestContext.newPage();
  await guest.goto("/sign-in");
  await guest.getByLabel("Email").fill(guestEmail);
  await guest.getByRole("button", { name: "Sign in" }).click();
  await expect(guest.getByTestId("no-organization")).toBeVisible({ timeout: 20_000 });
  await guest.goto(new URL(link).pathname + new URL(link).hash);
  await expect(guest.getByTestId("accept-invitation")).toBeVisible();
  expect(new URL(guest.url()).hash).toBe(""); // the token left the address bar
  await guest.getByTestId("accept-invitation").click();
  await expect(guest.getByRole("heading", { name: `Welcome to ${orgName}` })).toBeVisible();
  await guest.getByTestId("go-to-organization").click();
  await expect(guest.getByTestId("org-switcher")).toContainText(orgName);
  // A manager is not an administrator: no admin navigation, and the API agrees.
  await expect(guest.getByRole("link", { name: "Invitations" })).toHaveCount(0);
  await guest.goto("/audit");
  await expect(guest.getByTestId("admin-required")).toBeVisible();

  // The invitation is single-use.
  await stranger.goto(new URL(link).pathname + new URL(link).hash);
  await stranger.getByTestId("accept-invitation").click();
  await expect(stranger.getByRole("heading", { name: "Invitation already used" })).toBeVisible();

  // --- the owner suspends the guest, who immediately loses access (AZ-16) -------------
  await owner.goto("/members");
  const guestRow = owner.locator("li", { hasText: guestEmail });
  await expect(guestRow).toBeVisible();
  owner.once("dialog", (dialog) => void dialog.accept());
  await guestRow.getByRole("button", { name: "Suspend" }).click();
  await expect(owner.getByText("was suspended")).toBeVisible();
  await guest.goto("/members");
  await expect(guest.getByTestId("no-organization")).toBeVisible();
  await expect(guest.getByText(/is suspended/)).toBeVisible();

  // --- everything above is in the audit log ------------------------------------------
  await owner.goto("/audit");
  const audit = owner.getByTestId("audit-table");
  for (const action of ["organization.created", "invitation.created", "invitation.accepted", "membership.suspended"]) {
    await expect(audit).toContainText(action);
  }

  // --- sign out ---------------------------------------------------------------------
  await owner.getByTestId("user-menu").click();
  await owner.getByTestId("sign-out").click();
  await expect(owner).toHaveURL(/\/sign-in$/);

  await Promise.all([ownerContext.close(), strangerContext.close(), guestContext.close()]);
});

test("the last owner cannot leave", async ({ page }) => {
  const id = unique();
  const email = `solo-${id}@example.com`;
  await page.goto("/sign-in");
  await page.getByLabel("Email").fill(email);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByTestId("no-organization")).toBeVisible({ timeout: 20_000 });
  await page.getByLabel("Organization name").fill(`Solo ${id}`);
  await page.getByRole("button", { name: "Create organization" }).click();
  await expect(page.getByTestId("org-switcher")).toContainText(`Solo ${id}`);
  await page.goto("/members");
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "Leave" }).click();
  await expect(page.getByText("must keep at least one active owner")).toBeVisible();
});
