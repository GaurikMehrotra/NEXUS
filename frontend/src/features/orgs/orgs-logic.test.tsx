import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { fakeAuthClient, ORG, renderApp, renderPublic } from "@/test/app";
import { jsonResponse, problem, routeApi } from "@/test/fetch-mock";
import { renderWithProviders } from "@/test/render";
import { routerMock } from "@/test/setup";

import { AcceptInvitationPage, takeInvitationToken } from "./accept-invitation";
import type { MyOrganization } from "./api";
import { CreateOrganizationForm, slugify } from "./create-organization";
import { pickCurrent } from "./org-provider";

const TOKEN = "A".repeat(43);
const org = (over: Partial<MyOrganization>): MyOrganization => ({ ...ORG, ...over });

describe("pickCurrent", () => {
  const a = org({ id: "a", slug: "a" });
  const b = org({ id: "b", slug: "b" });
  const suspended = org({ id: "s", status: "suspended" });

  it("prefers the remembered active organization", () => {
    expect(pickCurrent([a, b], "b")?.id).toBe("b");
  });
  it("never selects a suspended membership, even if remembered", () => {
    expect(pickCurrent([suspended, a], "s")?.id).toBe("a");
    expect(pickCurrent([suspended], "s")).toBeNull();
  });
  it("falls back to the first active organization", () => {
    expect(pickCurrent([a, b], "gone")?.id).toBe("a");
    expect(pickCurrent([], null)).toBeNull();
  });
});

describe("slugify", () => {
  it.each([
    ["Acme Corp", "acme-corp"],
    ["  Ünïcode & Co.  ", "unicode-co"],
    ["---", ""],
    ["a".repeat(60), "a".repeat(40)],
  ])("%s -> %s", (input, expected) => {
    expect(slugify(input)).toBe(expected);
  });
});

describe("onboarding and organization switching", () => {
  it("shows onboarding when the user has no active organization, and creates one", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": () => jsonResponse([org({ status: "suspended", name: "Old Co" })]),
      "POST /api/v1/orgs": () => jsonResponse({ ...ORG, name: "New Co", slug: "new-co" }, 201),
    });
    renderApp(<p>app content</p>);
    expect(await screen.findByTestId("no-organization")).toBeInTheDocument();
    expect(screen.getByText(/Old Co is suspended/)).toBeInTheDocument();
    expect(screen.queryByText("app content")).not.toBeInTheDocument();
    await userEvent.type(screen.getByLabelText("Organization name"), "New Co");
    expect(screen.getByLabelText("URL name")).toHaveValue("new-co");
    await userEvent.click(screen.getByRole("button", { name: "Create organization" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST")).toBe(true));
    expect(seen.find((r) => r.method === "POST")!.body).toEqual({ name: "New Co", slug: "new-co" });
  });

  it("explains a taken URL name and keeps the form usable", async () => {
    routeApi({ "POST /api/v1/orgs": () => problem(409, "slug-taken", "That URL name is already taken.") });
    renderWithProviders(<CreateOrganizationForm onCreated={() => {}} />);
    await userEvent.type(screen.getByLabelText("Organization name"), "Acme");
    await userEvent.click(screen.getByRole("button", { name: "Create organization" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("That URL name is already taken.");
    expect(screen.getByLabelText("URL name")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("button", { name: "Create organization" })).toBeEnabled();
  });

  it("rejects an invalid URL name before calling the API", async () => {
    const seen = routeApi({});
    renderWithProviders(<CreateOrganizationForm onCreated={() => {}} />);
    await userEvent.type(screen.getByLabelText("Organization name"), "Acme");
    await userEvent.clear(screen.getByLabelText("URL name"));
    await userEvent.type(screen.getByLabelText("URL name"), "A_B");
    expect(screen.getByRole("button", { name: "Create organization" })).toBeDisabled();
    expect(seen).toHaveLength(0);
  });

  it("renders the app when an active organization exists", async () => {
    routeApi({ "GET /api/v1/me/organizations": () => jsonResponse([ORG]) });
    renderApp(<p>app content</p>);
    expect(await screen.findByText("app content")).toBeInTheDocument();
  });
});

describe("AcceptInvitationPage", () => {
  const route = (accept: () => Response) =>
    routeApi({ "POST /api/v1/invitations/accept": accept, "GET /api/v1/me/organizations": () => jsonResponse([ORG]) });

  it("takes the token from the URL fragment and removes it from the address bar", () => {
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    expect(takeInvitationToken()).toBe(TOKEN);
    expect(window.location.hash).toBe("");
    expect(takeInvitationToken()).toBe(TOKEN); // survives re-reads (e.g. a sign-in detour)
    window.sessionStorage.clear();
    window.history.replaceState(null, "", `/invitations/accept#token=not-a-token`);
    expect(takeInvitationToken()).toBeNull();
  });

  it("accepts for the signed-in user", async () => {
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    const seen = route(() => jsonResponse({ organization: { ...ORG, name: "Acme", role: "viewer" } }));
    renderPublic(<AcceptInvitationPage />, fakeAuthClient());
    await userEvent.click(await screen.findByTestId("accept-invitation"));
    expect(await screen.findByText("Welcome to Acme")).toBeInTheDocument();
    expect(seen.find((r) => r.path.endsWith("/accept"))!.body).toEqual({ token: TOKEN });
    await userEvent.click(screen.getByTestId("go-to-organization"));
    expect(routerMock.push).toHaveBeenCalledWith("/members");
    expect(window.localStorage.getItem("nexus.current-org:alice@example.com")).toBe(ORG.id);
  });

  it("sends signed-out visitors to sign in and returns them afterwards", async () => {
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    renderPublic(<AcceptInvitationPage />, fakeAuthClient({}, null));
    await waitFor(() => expect(routerMock.replace).toHaveBeenCalledWith("/sign-in?next=%2Finvitations%2Faccept"));
    expect(window.sessionStorage.getItem("nexus.pending-invitation")).toBe(TOKEN);
  });

  it.each([
    ["invitation-expired", 410, "Invitation expired"],
    ["invitation-revoked", 410, "Invitation revoked"],
    ["invitation-used", 410, "Invitation already used"],
    ["invitation-not-found", 404, "Invitation not found"],
  ])("explains %s", async (type, status, title) => {
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    route(() => problem(status, type, "x"));
    renderPublic(<AcceptInvitationPage />, fakeAuthClient());
    await userEvent.click(await screen.findByTestId("accept-invitation"));
    expect(await screen.findByText(title)).toBeInTheDocument();
  });

  it("tells a user on the wrong account to sign out, without leaking who was invited", async () => {
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    route(() => problem(403, "invitation-email-mismatch", "different address"));
    renderPublic(<AcceptInvitationPage />, fakeAuthClient());
    await userEvent.click(await screen.findByTestId("accept-invitation"));
    expect(await screen.findByText("Wrong account")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Sign out" })).toHaveAttribute("href", "/sign-out");
  });

  it("picks up a second invitation link opened in the same tab", async () => {
    const OTHER = "B".repeat(43);
    window.history.replaceState(null, "", `/invitations/accept#token=${TOKEN}`);
    const seen = route(() => problem(410, "invitation-used", "x"));
    renderPublic(<AcceptInvitationPage />, fakeAuthClient());
    await userEvent.click(await screen.findByTestId("accept-invitation"));
    expect(await screen.findByText("Invitation already used")).toBeInTheDocument();

    window.history.replaceState(null, "", `/invitations/accept#token=${OTHER}`);
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    await userEvent.click(await screen.findByTestId("accept-invitation"));
    await waitFor(() => expect(seen.filter((r) => r.path.endsWith("/accept")).at(-1)!.body).toEqual({ token: OTHER }));
  });

  it("handles a visit without a token", async () => {
    window.history.replaceState(null, "", "/invitations/accept");
    renderPublic(<AcceptInvitationPage />, fakeAuthClient());
    expect(await screen.findByText("No invitation")).toBeInTheDocument();
  });
});
