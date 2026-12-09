import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { jsonResponse, noContent, problem, routeApi } from "@/test/fetch-mock";
import { ORG, myOrganizations, renderApp } from "@/test/app";
import { member, profile } from "@/test/org-fixtures";

import { MembersPage } from "./members";

const page = (items: unknown[]) => () => jsonResponse({ items, next_cursor: null });
const owner = member();
const bob = member({ membership_id: "m-2", user_id: "u-2", display_name: "Bob Member", email: "bob@example.com", role: "member", etag: '"e2"' });
const otherOwner = member({ membership_id: "m-3", user_id: "u-3", display_name: "Olive Owner", email: "olive@example.com", role: "owner" });

const base = (role: "owner" | "admin" | "member" = "owner") => ({
  "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role }),
  "GET /api/v1/me": () => jsonResponse(profile),
  "GET /api/v1/orgs/11111111-1111-4111-8111-111111111111/departments": page([{ id: "d-1", name: "Legal", created_at: "2026-01-01T00:00:00Z" }]),
});
const MEMBERS = "/api/v1/orgs/11111111-1111-4111-8111-111111111111/members";

describe("MembersPage", () => {
  it("lets an admin change a role, sending the member's ETag", async () => {
    const seen = routeApi({
      ...base(),
      [`GET ${MEMBERS}`]: page([owner, bob]),
      [`PATCH ${MEMBERS}/m-2`]: () => jsonResponse({ ...bob, role: "manager" }),
    });
    renderApp(<MembersPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Role for Bob Member"), "manager");
    await waitFor(() => expect(seen.some((r) => r.method === "PATCH")).toBe(true));
    const patch = seen.find((r) => r.method === "PATCH")!;
    expect(patch.body).toEqual({ role: "manager" });
    expect(patch.headers.get("If-Match")).toBe('"e2"');
    expect(await screen.findByText("Bob Member is now Manager.")).toBeInTheDocument();
  });

  it("explains the last-owner rule when the API refuses", async () => {
    routeApi({
      ...base(),
      [`GET ${MEMBERS}`]: page([owner, otherOwner]),
      [`PATCH ${MEMBERS}/m-3`]: () => problem(409, "last-owner", "An organization must keep at least one active owner."),
    });
    renderApp(<MembersPage />);
    await userEvent.selectOptions(await screen.findByLabelText("Role for Olive Owner"), "member");
    expect(await screen.findByText(/must keep at least one active owner/)).toBeInTheDocument();
  });

  it("offers suspend and remove for others, and leave for yourself", async () => {
    routeApi({ ...base(), [`GET ${MEMBERS}`]: page([owner, bob]), [`DELETE ${MEMBERS}/m-2`]: noContent });
    vi.spyOn(window, "confirm").mockReturnValue(true);
    renderApp(<MembersPage />);
    const bobRow = await screen.findByTestId("member-m-2");
    expect(within(bobRow).getByRole("button", { name: "Suspend" })).toBeInTheDocument();
    const ownRow = screen.getByTestId("member-m-1");
    expect(within(ownRow).getByRole("button", { name: "Leave" })).toBeInTheDocument();
    expect(within(ownRow).queryByRole("button", { name: "Suspend" })).not.toBeInTheDocument();
    expect(within(ownRow).queryByLabelText("Role for Alice Owner")).not.toBeInTheDocument();
    await userEvent.click(within(bobRow).getByRole("button", { name: "Remove" }));
    expect(await screen.findByText("Bob Member was removed.")).toBeInTheDocument();
  });

  it("does not let an admin edit an owner", async () => {
    routeApi({ ...base("admin"), [`GET ${MEMBERS}`]: page([bob, otherOwner]) });
    renderApp(<MembersPage />);
    const ownerRow = await screen.findByTestId("member-m-3");
    expect(within(ownerRow).queryByRole("button")).not.toBeInTheDocument();
    expect(within(ownerRow).queryByRole("combobox")).not.toBeInTheDocument();
    // An admin may not grant ownership.
    const options = within(await screen.findByLabelText("Role for Bob Member")).getAllByRole("option").map((o) => o.textContent);
    expect(options).not.toContain("Owner");
  });

  it("shows plain members a read-only list without emails or controls", async () => {
    routeApi({
      ...base("member"),
      [`GET ${MEMBERS}`]: page([{ ...bob, email: null, status: null, joined_at: null, etag: null }]),
    });
    renderApp(<MembersPage />);
    expect(await screen.findByText("Bob Member")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.queryByText("bob@example.com")).not.toBeInTheDocument();
  });

  it("pages through members with Load more", async () => {
    let calls = 0;
    routeApi({
      ...base(),
      [`GET ${MEMBERS}`]: ({ search }) => {
        calls += 1;
        return search.includes("cursor=c2") ? jsonResponse({ items: [bob], next_cursor: null }) : jsonResponse({ items: [owner], next_cursor: "c2" });
      },
    });
    renderApp(<MembersPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Load more" }));
    expect(await screen.findByText("Bob Member")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    expect(calls).toBe(2);
  });

  it("shows an error with retry when the API fails", async () => {
    routeApi({ ...base(), [`GET ${MEMBERS}`]: () => problem(500, "internal", "Something broke.") });
    renderApp(<MembersPage />);
    expect(await screen.findByRole("alert")).toHaveTextContent("Something broke.");
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
