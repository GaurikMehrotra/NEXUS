import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, noContent, problem, routeApi } from "@/test/fetch-mock";
import { member } from "@/test/org-fixtures";

import { AuditPage } from "./audit";
import { DepartmentsPage } from "./departments";
import { GroupsPage } from "./groups";

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const page = (items: unknown[]) => () => jsonResponse({ items, next_cursor: null });
const dept = { id: "d-1", name: "Legal", created_at: "2026-01-01T00:00:00Z" };
const group = { id: "g-1", name: "Auditors", description: "Read audits", member_count: 1, created_at: "2026-01-01T00:00:00Z" };

describe("DepartmentsPage", () => {
  it("creates, and reports duplicate names", async () => {
    routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/departments`]: page([dept]),
      [`POST ${O}/departments`]: () => problem(409, "name-taken", "A department with this name already exists."),
    });
    renderApp(<DepartmentsPage />);
    await userEvent.type(await screen.findByLabelText("New department name"), "Legal");
    await userEvent.click(screen.getByRole("button", { name: "Add" }));
    expect(await screen.findByText(/already exists/)).toBeInTheDocument();
  });

  it("renames and deletes (with confirmation)", async () => {
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/departments`]: page([dept]),
      [`PATCH ${O}/departments/d-1`]: () => jsonResponse({ ...dept, name: "Compliance" }),
      [`DELETE ${O}/departments/d-1`]: noContent,
    });
    renderApp(<DepartmentsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Rename Legal" }));
    const input = screen.getByLabelText("Department name");
    await userEvent.clear(input);
    await userEvent.type(input, "Compliance");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    await userEvent.click(await screen.findByRole("button", { name: "Delete Legal" }));
    expect(confirm).toHaveBeenCalledWith(expect.stringContaining("no department"));
    expect(seen.find((r) => r.method === "PATCH")!.body).toEqual({ name: "Compliance" });
    expect(seen.some((r) => r.method === "DELETE")).toBe(true);
  });

  it("is read-only for non-admins", async () => {
    routeApi({
      "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "member" }),
      [`GET ${O}/departments`]: page([dept]),
    });
    renderApp(<DepartmentsPage />);
    expect(await screen.findByText("Legal")).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("New department name")).not.toBeInTheDocument();
  });
});

describe("GroupsPage", () => {
  const bob = member({ membership_id: "m-2", display_name: "Bob Member", email: "bob@example.com", role: "member" });
  const alice = member();

  it("manages group membership through the real endpoints", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/groups`]: page([group]),
      [`GET ${O}/groups/g-1/members`]: page([alice]),
      [`GET ${O}/members`]: page([alice, bob]),
      [`PUT ${O}/groups/g-1/members/m-2`]: noContent,
      [`DELETE ${O}/groups/g-1/members/m-1`]: noContent,
    });
    renderApp(<GroupsPage />);
    await userEvent.click(await screen.findByRole("button", { name: /Auditors/ }));
    const detail = await screen.findByTestId("group-detail");
    // Members already in the group are not offered again.
    const options = within(within(detail).getByLabelText("Member to add")).getAllByRole("option").map((o) => o.textContent?.trim());
    expect(options).toEqual(["Choose a member…", "Bob Member (bob@example.com)"]);
    await userEvent.selectOptions(within(detail).getByLabelText("Member to add"), "m-2");
    await userEvent.click(within(detail).getByRole("button", { name: "Add" }));
    await userEvent.click(within(detail).getByRole("button", { name: "Remove Alice Owner from Auditors" }));
    expect(seen.map((r) => `${r.method} ${r.path.replace(O, "")}`)).toEqual(
      expect.arrayContaining(["PUT /groups/g-1/members/m-2", "DELETE /groups/g-1/members/m-1"]),
    );
  });

  it("is closed to non-admins", async () => {
    routeApi({ "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "manager" }) });
    renderApp(<GroupsPage />);
    expect(await screen.findByTestId("admin-required")).toBeInTheDocument();
  });
});

describe("AuditPage", () => {
  const event = {
    id: 7,
    action: "membership.updated",
    actor_user_id: "u-1",
    actor_display_name: "Alice Owner",
    target_type: "membership",
    target_id: "m-2",
    decision: "not_applicable",
    via_elevation: false,
    request_id: "req-123",
    metadata: {},
    created_at: "2026-01-02T10:00:00Z",
  };

  it("lists events and filters by category via the API's prefix match", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/audit-events`]: page([event]),
    });
    renderApp(<AuditPage />);
    expect(await screen.findByText("membership.updated")).toBeInTheDocument();
    expect(screen.getByText("req-123")).toBeInTheDocument();
    await userEvent.selectOptions(screen.getByLabelText("Filter events"), "Invitations");
    await screen.findByTestId("audit-table");
    expect(seen.some((r) => r.search.includes("action=invitation."))).toBe(true);
  });

  it("is closed to non-admins", async () => {
    routeApi({ "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "member" }) });
    renderApp(<AuditPage />);
    expect(await screen.findByTestId("admin-required")).toBeInTheDocument();
  });
});
