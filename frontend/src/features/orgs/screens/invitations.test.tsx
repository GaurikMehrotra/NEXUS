import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, noContent, problem, routeApi } from "@/test/fetch-mock";

import { InvitationsPage } from "./invitations";

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const empty = () => jsonResponse({ items: [], next_cursor: null });
const pending = {
  id: "i-1",
  email: "pat@example.com",
  role: "member",
  department_id: null,
  status: "pending",
  created_at: "2026-01-01T00:00:00Z",
  expires_at: "2099-01-04T00:00:00Z",
  invited_by: "u-1",
};
const created = { ...pending, token: "T".repeat(43), accept_url: `http://localhost:3000/invitations/accept#token=${"T".repeat(43)}` };

describe("InvitationsPage", () => {
  it("creates an invitation with an Idempotency-Key and shows the link once", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/departments`]: empty,
      [`GET ${O}/invitations`]: empty,
      [`POST ${O}/invitations`]: () => jsonResponse(created, 201),
    });
    renderApp(<InvitationsPage />);
    await userEvent.type(await screen.findByLabelText("Email"), "pat@example.com");
    await userEvent.selectOptions(screen.getByLabelText("Role"), "viewer");
    await userEvent.click(screen.getByRole("button", { name: "Create invitation" }));

    const link = (await screen.findByLabelText("Invitation link")) as HTMLInputElement;
    expect(link.value).toBe(created.accept_url);
    expect(link.value).toContain("#token="); // fragment, never a query string
    const post = seen.find((r) => r.method === "POST")!;
    expect(post.body).toEqual({ email: "pat@example.com", role: "viewer", department_id: null });
    expect(post.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(screen.getByText(/shown once/)).toBeInTheDocument();
  });

  it("reports rate limiting and duplicate invitations", async () => {
    let status = 429;
    routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/departments`]: empty,
      [`GET ${O}/invitations`]: empty,
      [`POST ${O}/invitations`]: () =>
        status === 429 ? problem(429, "rate-limited", "Too many invitations.") : problem(409, "invitation-pending", "An invitation for this email is already pending."),
    });
    renderApp(<InvitationsPage />);
    await userEvent.type(await screen.findByLabelText("Email"), "pat@example.com");
    await userEvent.click(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByText(/Try again later/)).toBeInTheDocument();
    status = 409;
    await userEvent.click(screen.getByRole("button", { name: "Create invitation" }));
    expect(await screen.findByText(/already pending/)).toBeInTheDocument();
  });

  it("lists and revokes pending invitations", async () => {
    let revoked = false;
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}/departments`]: empty,
      [`GET ${O}/invitations`]: () => jsonResponse({ items: revoked ? [] : [pending], next_cursor: null }),
      [`DELETE ${O}/invitations/i-1`]: () => {
        revoked = true;
        return noContent();
      },
    });
    renderApp(<InvitationsPage />);
    await userEvent.click(await screen.findByRole("button", { name: "Revoke invitation for pat@example.com" }));
    await waitFor(() => expect(seen.some((r) => r.method === "DELETE")).toBe(true));
    expect(await screen.findByText("No invitations.")).toBeInTheDocument();
  });

  it("is closed to non-admins", async () => {
    routeApi({ "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "member" }) });
    renderApp(<InvitationsPage />);
    expect(await screen.findByTestId("admin-required")).toHaveTextContent("Administrators only");
    expect(screen.queryByLabelText("Email")).not.toBeInTheDocument();
  });
});
