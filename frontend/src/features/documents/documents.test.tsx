import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";

import { jsonResponse, noContent, problem, routeApi } from "@/test/fetch-mock";
import { ORG, myOrganizations, renderApp } from "@/test/app";
import { member, profile } from "@/test/org-fixtures";

import { AccessPage } from "./screens/access";
import { CollectionsPage } from "./screens/collections";
import { DocumentDetailPage } from "./screens/document-detail";
import { DocumentsPage } from "./screens/documents";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn() }),
  usePathname: () => "/documents",
}));

const O = "/api/v1/orgs/11111111-1111-4111-8111-111111111111";
const page = (items: unknown[]) => () => jsonResponse({ items, next_cursor: null });

const version = (over: Record<string, unknown> = {}) => ({
  id: "v-1",
  version_no: 1,
  original_filename: "policy.pdf",
  size_bytes: 2048,
  sha256: "a".repeat(64),
  detected_format: "pdf",
  detected_mime: "application/pdf",
  processing_status: "queued",
  is_current: false,
  page_count: null,
  error_code: null,
  uploaded_by: "u-1",
  created_at: "2026-01-02T00:00:00Z",
  completed_at: null,
  ...over,
});
const doc = (over: Record<string, unknown> = {}) => ({
  id: "d-1",
  title: "Leave policy",
  classification: "internal",
  lifecycle_status: "active",
  collection_id: "c-1",
  collection_name: "HR",
  owner_user_id: "u-1",
  owner_name: "Alice Owner",
  tags: ["hr"],
  inherit_collection_acl: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-02T00:00:00Z",
  current_version: null,
  latest_version: version(),
  access: { readable: true, manageable: true, contributable: true },
  ...over,
});
const collection = (over: Record<string, unknown> = {}) => ({
  id: "c-1",
  name: "HR",
  description: "People docs",
  default_classification: "internal",
  archived: false,
  document_count: 2,
  can_manage: true,
  can_contribute: true,
  created_at: "2026-01-01T00:00:00Z",
  updated_at: "2026-01-01T00:00:00Z",
  ...over,
});
const bob = member({
  membership_id: "m-2",
  user_id: "u-2",
  display_name: "Bob Member",
  role: "member",
});
const grant = (over: Record<string, unknown> = {}) => ({
  id: "g-1",
  scope: "document",
  principal_type: "user",
  principal_id: "u-2",
  principal_name: "Bob Member",
  permission: "read",
  effect: "allow",
  created_at: "2026-01-02T00:00:00Z",
  revoked_at: null,
  ...over,
});

const base = (role: "owner" | "member" = "owner") => ({
  "GET /api/v1/me/organizations": myOrganizations({ ...ORG, role }),
  "GET /api/v1/me": () => jsonResponse(profile),
  [`GET ${O}/collections`]: page([collection()]),
  [`GET ${O}/members`]: page([member(), bob]),
  [`GET ${O}/groups`]: page([]),
  [`GET ${O}/departments`]: page([]),
});

describe("DocumentsPage", () => {
  it("lists documents, marks managed-not-readable ones and sends the sort to the server", async () => {
    const seen = routeApi({
      ...base(),
      [`GET ${O}/documents`]: page([
        doc(),
        doc({
          id: "d-2",
          title: "Salary bands",
          classification: "restricted",
          access: { readable: false, manageable: true, contributable: false },
        }),
      ]),
    });
    renderApp(<DocumentsPage />);
    const table = await screen.findByTestId("documents-table");
    expect(within(table).getByRole("link", { name: "Leave policy" })).toHaveAttribute("href", "/documents/d-1");
    expect(within(table).getAllByTestId("managed-not-readable")).toHaveLength(1);
    expect(within(table).getAllByText("Queued").length).toBeGreaterThan(0);

    await userEvent.click(within(table).getByRole("button", { name: /title/i }));
    await waitFor(() =>
      expect(seen.filter((r) => r.path === `${O}/documents`).some((r) => r.search.includes("sort="))).toBe(true),
    );
  });

  it("filters by search text on the server", async () => {
    const seen = routeApi({ ...base(), [`GET ${O}/documents`]: page([]) });
    renderApp(<DocumentsPage />);
    await userEvent.type(await screen.findByRole("searchbox"), "leave");
    await waitFor(() =>
      expect(seen.some((r) => r.path === `${O}/documents` && r.search.includes("q=leave"))).toBe(true),
    );
  });
});

describe("DocumentDetailPage", () => {
  const detail = (d = doc()) => ({
    ...base(),
    [`GET ${O}/documents/d-1`]: () => jsonResponse(d, 200, { etag: '"e1"' }),
    [`GET ${O}/documents/d-1/versions`]: () => jsonResponse([version()]),
    [`GET ${O}/documents/d-1/acl`]: () =>
      jsonResponse([grant(), grant({ id: "g-2", revoked_at: "2026-01-03T00:00:00Z" })]),
  });

  it("shows versions and the revocation history, and downloads through a signed URL", async () => {
    routeApi({
      ...detail(),
      [`POST ${O}/documents/d-1/versions/v-1/download`]: () =>
        jsonResponse({
          url: "http://localhost/signed",
          filename: "policy.pdf",
          expires_at: "2026-01-01T00:05:00Z",
        }),
    });
    const assign = vi.fn();
    Object.defineProperty(window, "location", {
      value: { ...window.location, assign },
      writable: true,
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    expect(await screen.findByText("policy.pdf", { exact: false })).toBeInTheDocument();
    expect(screen.getByTestId("acl-active")).toHaveTextContent("Bob Member");
    expect(screen.getByTestId("acl-history")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Download v1" }));
    await waitFor(() => expect(assign).toHaveBeenCalledWith("http://localhost/signed"));
  });

  it("shows per-stage processing, and reprocesses a failed version", async () => {
    const failed = {
      version_id: "v-1",
      document_id: "d-1",
      status: "failed",
      error_code: "no_text",
      page_count: null,
      embedding_model: null,
      completed_at: null,
      stages: [
        {
          stage: "extract",
          attempt: 1,
          status: "failed",
          started_at: "2026-01-01T00:00:00Z",
          finished_at: null,
          duration_ms: 12,
          error_code: "no_text",
          metrics: {},
        },
      ],
      job: {
        id: "j-1",
        kind: "ingest_version",
        status: "succeeded",
        attempts: 1,
        max_attempts: 5,
        run_after: "2026-01-01T00:00:00Z",
        last_error: null,
        created_at: "2026-01-01T00:00:00Z",
        finished_at: null,
      },
    };
    const seen = routeApi({
      ...detail(),
      [`GET ${O}/documents/d-1/versions/v-1/processing`]: () => jsonResponse(failed),
      [`POST ${O}/documents/d-1/versions/v-1/reprocess`]: () =>
        jsonResponse({ version_id: "v-1", status: "queued" }, 202),
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Processing" }));
    const panel = await screen.findByTestId("processing-v1");
    expect(panel).toHaveTextContent("Extract text");
    expect(panel).toHaveTextContent("no_text");
    await userEvent.click(within(panel).getByRole("button", { name: /Reprocess/ }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST" && r.path.endsWith("/reprocess"))).toBe(true));
  });

  it("adds and revokes grants, and explains a self-grant refusal", async () => {
    const seen = routeApi({
      ...detail(),
      [`POST ${O}/documents/d-1/acl`]: () => jsonResponse(grant({ id: "g-3" }), 201),
      [`DELETE ${O}/documents/d-1/acl/g-1`]: noContent,
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    const editor = await screen.findByTestId("acl-editor");
    await userEvent.selectOptions(within(editor).getByLabelText("Permission"), "manage");
    await userEvent.click(within(editor).getByRole("button", { name: "Add grant" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST")).toBe(true));
    expect(seen.find((r) => r.method === "POST")!.body).toMatchObject({
      principal_type: "user",
      permission: "manage",
      effect: "allow",
    });

    await userEvent.click(
      within(editor).getByRole("button", {
        name: /Revoke User: Bob Member read/,
      }),
    );
    await waitFor(() => expect(seen.some((r) => r.method === "DELETE")).toBe(true));
  });

  it("shows a refused self-grant as an error", async () => {
    routeApi({
      ...detail(),
      [`POST ${O}/documents/d-1/acl`]: () => problem(403, "self-grant-blocked", "You cannot grant yourself access."),
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    await userEvent.click(await screen.findByRole("button", { name: "Add grant" }));
    expect(await screen.findByText("You cannot grant yourself access.")).toBeInTheDocument();
  });

  it("explains managed-but-not-readable and offers an elevation to admins", async () => {
    const seen = routeApi({
      ...detail(
        doc({
          access: { readable: false, manageable: true, contributable: false },
        }),
      ),
      [`GET ${O}/elevations`]: () => jsonResponse([]),
      [`POST ${O}/elevations`]: () => jsonResponse({}, 201),
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    expect(await screen.findByTestId("not-readable-notice")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download/ })).not.toBeInTheDocument();
    await userEvent.type(await screen.findByLabelText("Reason for the elevation"), "Investigating a policy dispute");
    await userEvent.click(screen.getByRole("button", { name: "Take elevation" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST" && r.path === `${O}/elevations`)).toBe(true));
    expect(seen.find((r) => r.method === "POST" && r.path === `${O}/elevations`)!.body).toEqual({
      document_id: "d-1",
      reason: "Investigating a policy dispute",
      duration_minutes: 60,
    });
  });

  it("hides management for people who can only read", async () => {
    routeApi(
      detail(
        doc({
          access: { readable: true, manageable: false, contributable: false },
        }),
      ),
    );
    renderApp(<DocumentDetailPage documentId="d-1" />);
    await screen.findByTestId("document-detail");
    expect(screen.queryByTestId("acl-editor")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Archive" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Upload new version" })).not.toBeInTheDocument();
  });

  it("explains a permission decision in the preview", async () => {
    const decision = (allowed: boolean) => ({
      allowed,
      step: 6,
      reason: "explicit allow",
      via_elevation: false,
    });
    routeApi({
      ...detail(),
      [`GET ${O}/documents/d-1/access-preview`]: () =>
        jsonResponse({
          user_id: "u-2",
          display_name: "Bob Member",
          role: "member",
          membership_status: "active",
          department: null,
          groups: [],
          read: decision(true),
          contribute: decision(false),
          manage: decision(false),
          grants: [{ ...grant(), applies_to_user: true }],
        }),
    });
    renderApp(<DocumentDetailPage documentId="d-1" />);
    await screen.findByRole("option", { name: "Bob Member" });
    await userEvent.selectOptions(screen.getByLabelText("Person to check"), "u-2");
    const read = await screen.findByTestId("decision-read");
    expect(read).toHaveTextContent("Allowed");
    expect(screen.getByTestId("decision-manage")).toHaveTextContent("Denied");
  });
});

describe("CollectionsPage", () => {
  it("creates a collection and surfaces API refusals when deleting", async () => {
    const seen = routeApi({
      ...base(),
      [`POST ${O}/collections`]: () => jsonResponse(collection({ id: "c-2", name: "Legal" }), 201),
      [`DELETE ${O}/collections/c-1`]: () =>
        problem(409, "collection-not-empty", "Only an empty collection can be deleted."),
      [`GET ${O}/collections/c-1/acl`]: () => jsonResponse([]),
    });
    renderApp(<CollectionsPage />);
    await userEvent.type(await screen.findByLabelText("Name"), "Legal");
    await userEvent.click(screen.getByRole("button", { name: "Create collection" }));
    await waitFor(() => expect(seen.some((r) => r.method === "POST")).toBe(true));
    expect(seen.find((r) => r.method === "POST")!.body).toMatchObject({
      name: "Legal",
      default_classification: "internal",
    });

    const card = await screen.findByTestId("collection-c-1");
    await userEvent.click(within(card).getByRole("button", { name: "Manage" }));
    await userEvent.click(await within(card).findByRole("button", { name: "Delete" }));
    expect(await within(card).findByText(/Only an empty collection/)).toBeInTheDocument();
  });

  it("does not offer management without the manage permission", async () => {
    routeApi({
      ...base("member"),
      [`GET ${O}/collections`]: page([collection({ can_manage: false })]),
    });
    renderApp(<CollectionsPage />);
    const card = await screen.findByTestId("collection-c-1");
    expect(within(card).queryByRole("button", { name: "Manage" })).not.toBeInTheDocument();
  });
});

describe("AccessPage", () => {
  it("lists active elevations, lets you end one, and shows access changes", async () => {
    const elevation = {
      id: "e-1",
      user_id: "u-1",
      user_name: "Alice Owner",
      document_id: "d-1",
      collection_id: null,
      target_title: "Leave policy",
      reason: "Dispute review",
      granted_at: "2026-01-01T00:00:00Z",
      expires_at: "2026-01-01T01:00:00Z",
      revoked_at: null,
      state: "active",
    };
    const seen = routeApi({
      ...base(),
      [`GET ${O}/elevations`]: () => jsonResponse([elevation]),
      [`DELETE ${O}/elevations/e-1`]: noContent,
      [`GET ${O}/access-review`]: () =>
        jsonResponse({
          active_elevations: [elevation],
          changes_affecting_you: [
            {
              id: 1,
              action: "grant.created",
              actor_user_id: "u-2",
              created_at: "2026-01-01T00:00:00Z",
              target_type: "document",
              target_id: "d-1",
            },
          ],
        }),
    });
    renderApp(<AccessPage />);
    const row = await screen.findByTestId("elevation-e-1");
    expect(row).toHaveTextContent("Leave policy");
    expect(await screen.findByTestId("access-review")).toHaveTextContent("grant.created");
    await userEvent.click(within(row).getByRole("button", { name: "End elevation" }));
    await waitFor(() => expect(seen.some((r) => r.method === "DELETE")).toBe(true));
  });
});
