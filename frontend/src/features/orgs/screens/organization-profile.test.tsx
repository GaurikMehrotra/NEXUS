import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { ORG, myOrganizations, renderApp } from "@/test/app";
import { jsonResponse, problem, routeApi } from "@/test/fetch-mock";
import { profile } from "@/test/org-fixtures";

import { OrganizationPage } from "./organization";
import { ProfilePage } from "./profile";

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const orgBody = { id: ORG.id, name: "Acme", slug: "acme", your_role: "owner", created_at: "2026-01-01T00:00:00Z" };

describe("OrganizationPage", () => {
  it("renames with If-Match and confirms", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}`]: () => jsonResponse(orgBody, 200, { etag: '"v1"' }),
      [`PATCH ${O}`]: () => jsonResponse({ ...orgBody, name: "Acme Corp" }),
    });
    renderApp(<OrganizationPage />);
    const input = await screen.findByLabelText("Organization name");
    await userEvent.clear(input);
    await userEvent.type(input, "Acme Corp");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    const patch = seen.find((r) => r.method === "PATCH")!;
    expect(patch.body).toEqual({ name: "Acme Corp" });
    expect(patch.headers.get("If-Match")).toBe('"v1"');
  });

  it("tells the user when someone else changed the organization (412)", async () => {
    routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      [`GET ${O}`]: () => jsonResponse(orgBody, 200, { etag: '"v1"' }),
      [`PATCH ${O}`]: () => problem(412, "precondition-failed", "The resource changed."),
    });
    renderApp(<OrganizationPage />);
    const input = await screen.findByLabelText("Organization name");
    await userEvent.type(input, " 2");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/Someone else changed this organization/)).toBeInTheDocument();
  });

  it("is read-only for non-admins", async () => {
    routeApi({ "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role: "viewer" }) });
    renderApp(<OrganizationPage />);
    expect(await screen.findByText("Viewer")).toBeInTheDocument();
    expect(screen.queryByLabelText("Organization name")).not.toBeInTheDocument();
  });
});

describe("ProfilePage", () => {
  it("updates the display name; email is read-only", async () => {
    const seen = routeApi({
      "GET /api/v1/me/organizations": myOrganizations(ORG),
      "GET /api/v1/me": () => jsonResponse(profile),
      "PATCH /api/v1/me": () => jsonResponse({ ...profile, display_name: "Alice B." }),
    });
    renderApp(<ProfilePage />);
    expect(await screen.findByLabelText("Email")).toHaveAttribute("readonly");
    const name = screen.getByLabelText("Display name");
    await userEvent.clear(name);
    await userEvent.type(name, "Alice B.");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Saved.")).toBeInTheDocument();
    expect(seen.find((r) => r.method === "PATCH")!.body).toEqual({ display_name: "Alice B." });
  });
});
