"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { usePaged } from "@/features/orgs/api";
import { api, call, type Schemas } from "@/lib/api/client";
import { uploadWithProgress } from "@/lib/api/upload";

export type Collection = Schemas["CollectionOut"];
export type DocumentItem = Schemas["DocumentOut"];
export type DocVersion = Schemas["VersionOut"];
export type Classification = Schemas["Classification"];
export type Lifecycle = Schemas["DocumentLifecycle"];
export type ProcessingStatus = Schemas["ProcessingStatus"];
export type Grant = Schemas["GrantOut"];
export type GrantCreate = Schemas["GrantCreate"];
export type Preview = Schemas["PreviewOut"];
export type Elevation = Schemas["ElevationOut"];
export type AccessReview = Schemas["AccessReviewOut"];
export type Processing = Schemas["ProcessingOut"];
export type StageRun = Schemas["StageRunOut"];
export type PermissionName = Schemas["Permission"];

export const CLASSIFICATIONS: Classification[] = ["public", "internal", "confidential", "restricted"];
export const CLASSIFICATION_HELP: Record<Classification, string> = {
  public: "Every member can read it (reserved for external sharing later).",
  internal: "Every member can read it.",
  confidential: "Nobody by default; collection grants apply.",
  restricted: "Nobody by default; only grants on the document itself apply.",
};

export interface DocumentFilters {
  q: string;
  collectionId: string;
  classification: Classification | "";
  lifecycle: "active" | "archived";
  status: ProcessingStatus | "";
  tag: string;
  sort: "updated_at" | "created_at" | "title";
  direction: "asc" | "desc";
}

export const DEFAULT_FILTERS: DocumentFilters = {
  q: "",
  collectionId: "",
  classification: "",
  lifecycle: "active",
  status: "",
  tag: "",
  sort: "updated_at",
  direction: "desc",
};

export const dkeys = {
  collections: (orgId: string, includeArchived = false) => ["org", orgId, "collections", { includeArchived }] as const,
  collection: (orgId: string, id: string) => ["org", orgId, "collections", id] as const,
  documents: (orgId: string, filters?: DocumentFilters) =>
    (filters ? ["org", orgId, "documents", filters] : ["org", orgId, "documents"]) as readonly unknown[],
  document: (orgId: string, id: string) => ["org", orgId, "document", id] as const,
  versions: (orgId: string, id: string) => ["org", orgId, "document", id, "versions"] as const,
  processing: (orgId: string, id: string, versionId: string) =>
    ["org", orgId, "document", id, "processing", versionId] as const,
  acl: (orgId: string, kind: string, id: string) => ["org", orgId, "acl", kind, id] as const,
  preview: (orgId: string, id: string, userId: string) => ["org", orgId, "document", id, "preview", userId] as const,
  elevations: (orgId: string, state: string) => ["org", orgId, "elevations", state] as const,
  review: (orgId: string) => ["org", orgId, "access-review"] as const,
};

/* --- collections ------------------------------------------------------------------ */

export function useCollections(orgId: string, includeArchived = false) {
  return usePaged<Collection>(
    dkeys.collections(orgId, includeArchived),
    async (cursor) =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/collections", {
            params: {
              path: { org_id: orgId },
              query: { include_archived: includeArchived, limit: 100, cursor },
            },
          }),
        )
      ).data,
  );
}

export function useCollection(orgId: string, id: string) {
  return useQuery({
    queryKey: dkeys.collection(orgId, id),
    queryFn: async () => {
      const { data, response } = await call(
        api.GET("/api/v1/orgs/{org_id}/collections/{collection_id}", {
          params: { path: { org_id: orgId, collection_id: id } },
        }),
      );
      return { collection: data, etag: response.headers.get("etag") };
    },
  });
}

function useInvalidateCollections(orgId: string) {
  const queryClient = useQueryClient();
  return () => queryClient.invalidateQueries({ queryKey: ["org", orgId, "collections"] });
}

export function useCreateCollection(orgId: string) {
  const invalidate = useInvalidateCollections(orgId);
  return useMutation({
    mutationFn: async (body: Schemas["CollectionCreate"]) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/collections", {
            params: { path: { org_id: orgId } },
            body,
          }),
        )
      ).data,
    onSuccess: invalidate,
  });
}

export function useUpdateCollection(orgId: string) {
  const invalidate = useInvalidateCollections(orgId);
  return useMutation({
    mutationFn: async ({
      collection,
      etag,
      changes,
    }: {
      collection: Collection;
      etag?: string | null;
      changes: Schemas["CollectionUpdate"];
    }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/collections/{collection_id}", {
            params: {
              path: { org_id: orgId, collection_id: collection.id },
              header: etag ? { "If-Match": etag } : {},
            },
            body: changes,
          }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useSetCollectionArchived(orgId: string) {
  const invalidate = useInvalidateCollections(orgId);
  return useMutation({
    mutationFn: async ({ id, archive }: { id: string; archive: boolean }) => {
      const params = { params: { path: { org_id: orgId, collection_id: id } } };
      return (
        await call(
          archive
            ? api.POST("/api/v1/orgs/{org_id}/collections/{collection_id}/archive", params)
            : api.POST("/api/v1/orgs/{org_id}/collections/{collection_id}/restore", params),
        )
      ).data;
    },
    onSuccess: invalidate,
  });
}

export function useDeleteCollection(orgId: string) {
  const invalidate = useInvalidateCollections(orgId);
  return useMutation({
    mutationFn: async (id: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/collections/{collection_id}", {
          params: { path: { org_id: orgId, collection_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

/* --- documents ----------------------------------------------------------------------- */

export function useDocuments(orgId: string, filters: DocumentFilters) {
  return usePaged<DocumentItem>(
    dkeys.documents(orgId, filters),
    async (cursor) =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/documents", {
            params: {
              path: { org_id: orgId },
              query: {
                q: filters.q || undefined,
                collection_id: filters.collectionId || undefined,
                classification: filters.classification || undefined,
                lifecycle: filters.lifecycle,
                processing_status: filters.status || undefined,
                tag: filters.tag || undefined,
                sort: filters.sort,
                direction: filters.direction,
                limit: 25,
                cursor,
              },
            },
          }),
        )
      ).data,
  );
}

export function useDocument(orgId: string, id: string) {
  return useQuery({
    queryKey: dkeys.document(orgId, id),
    queryFn: async () => {
      const { data, response } = await call(
        api.GET("/api/v1/orgs/{org_id}/documents/{document_id}", {
          params: { path: { org_id: orgId, document_id: id } },
        }),
      );
      return { document: data, etag: response.headers.get("etag") };
    },
  });
}

/** Anything that can change who sees what, or what a document looks like, refetches. */
function useInvalidateDocuments(orgId: string) {
  const queryClient = useQueryClient();
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "documents"] }),
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "document"] }),
      queryClient.invalidateQueries({
        queryKey: ["org", orgId, "collections"],
      }),
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "acl"] }),
    ]);
}

export function useUpdateDocument(orgId: string, id: string) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: async ({ etag, changes }: { etag?: string | null; changes: Schemas["DocumentUpdate"] }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/documents/{document_id}", {
            params: {
              path: { org_id: orgId, document_id: id },
              header: etag ? { "If-Match": etag } : {},
            },
            body: changes,
          }),
        )
      ).data,
    onSettled: invalidate,
  });
}

export function useSetDocumentArchived(orgId: string, id: string) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: async (archive: boolean) => {
      const params = { params: { path: { org_id: orgId, document_id: id } } };
      return (
        await call(
          archive
            ? api.POST("/api/v1/orgs/{org_id}/documents/{document_id}/archive", params)
            : api.POST("/api/v1/orgs/{org_id}/documents/{document_id}/restore", params),
        )
      ).data;
    },
    onSuccess: invalidate,
  });
}

export function useDeleteDocument(orgId: string, id: string) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: async () =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/documents/{document_id}", {
          params: { path: { org_id: orgId, document_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export const IN_FLIGHT: readonly string[] = [
  "queued",
  "extracting",
  "chunking",
  "embedding",
  "indexing",
  "verifying",
];

export function useVersions(orgId: string, id: string) {
  return useQuery({
    queryKey: dkeys.versions(orgId, id),
    // Poll while any version is still being processed.
    refetchInterval: (query) => (query.state.data?.some((v) => IN_FLIGHT.includes(v.processing_status)) ? 3000 : false),
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/documents/{document_id}/versions", {
            params: { path: { org_id: orgId, document_id: id } },
          }),
        )
      ).data,
  });
}

export interface UploadInput {
  file: File;
  collectionId: string;
  allowDuplicate?: boolean;
  classification?: Classification;
  onProgress?: (fraction: number) => void;
}

export function useUploadDocument(orgId: string) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: ({ file, collectionId, allowDuplicate, classification, onProgress }: UploadInput) =>
      uploadWithProgress<DocumentItem>({
        path: `/api/v1/orgs/${orgId}/documents`,
        file,
        fields: {
          collection_id: collectionId,
          allow_duplicate: allowDuplicate ? "true" : "false",
          ...(classification ? { classification } : {}),
        },
        onProgress,
      }),
    onSuccess: invalidate,
  });
}

export function useUploadVersion(orgId: string, id: string) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: ({
      file,
      allowDuplicate,
      onProgress,
    }: {
      file: File;
      allowDuplicate?: boolean;
      onProgress?: (f: number) => void;
    }) =>
      uploadWithProgress<DocVersion>({
        path: `/api/v1/orgs/${orgId}/documents/${id}/versions`,
        file,
        fields: { allow_duplicate: allowDuplicate ? "true" : "false" },
        onProgress,
      }),
    onSuccess: invalidate,
  });
}

/** A fresh signed URL (valid for a few minutes) for one version. */
export async function requestDownload(orgId: string, documentId: string, versionId: string) {
  return (
    await call(
      api.POST("/api/v1/orgs/{org_id}/documents/{document_id}/versions/{version_id}/download", {
        params: {
          path: {
            org_id: orgId,
            document_id: documentId,
            version_id: versionId,
          },
        },
      }),
    )
  ).data;
}

/* --- access control lists ----------------------------------------------------------------- */

export type AclScope = { kind: "document" | "collection"; id: string };

export function useAcl(orgId: string, scope: AclScope) {
  return useQuery({
    queryKey: dkeys.acl(orgId, scope.kind, scope.id),
    queryFn: async () =>
      (
        await call(
          scope.kind === "document"
            ? api.GET("/api/v1/orgs/{org_id}/documents/{document_id}/acl", {
                params: { path: { org_id: orgId, document_id: scope.id } },
              })
            : api.GET("/api/v1/orgs/{org_id}/collections/{collection_id}/acl", {
                params: { path: { org_id: orgId, collection_id: scope.id } },
              }),
        )
      ).data,
  });
}

export function useAddGrant(orgId: string, scope: AclScope) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: async (body: GrantCreate) =>
      (
        await call(
          scope.kind === "document"
            ? api.POST("/api/v1/orgs/{org_id}/documents/{document_id}/acl", {
                params: { path: { org_id: orgId, document_id: scope.id } },
                body,
              })
            : api.POST("/api/v1/orgs/{org_id}/collections/{collection_id}/acl", {
                params: { path: { org_id: orgId, collection_id: scope.id } },
                body,
              }),
        )
      ).data,
    onSuccess: invalidate,
  });
}

export function useRevokeGrant(orgId: string, scope: AclScope) {
  const invalidate = useInvalidateDocuments(orgId);
  return useMutation({
    mutationFn: async (grantId: string) =>
      call(
        scope.kind === "document"
          ? api.DELETE("/api/v1/orgs/{org_id}/documents/{document_id}/acl/{grant_id}", {
              params: {
                path: {
                  org_id: orgId,
                  document_id: scope.id,
                  grant_id: grantId,
                },
              },
            })
          : api.DELETE("/api/v1/orgs/{org_id}/collections/{collection_id}/acl/{grant_id}", {
              params: {
                path: {
                  org_id: orgId,
                  collection_id: scope.id,
                  grant_id: grantId,
                },
              },
            }),
      ),
    onSuccess: invalidate,
  });
}

export function useAccessPreview(orgId: string, documentId: string, userId: string) {
  return useQuery({
    queryKey: dkeys.preview(orgId, documentId, userId),
    enabled: userId !== "",
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/documents/{document_id}/access-preview", {
            params: {
              path: { org_id: orgId, document_id: documentId },
              query: { user_id: userId },
            },
          }),
        )
      ).data,
  });
}

/* --- elevation and access review ----------------------------------------------------------- */

export function useElevations(orgId: string, state: "active" | "all") {
  return useQuery({
    queryKey: dkeys.elevations(orgId, state),
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/elevations", {
            params: { path: { org_id: orgId }, query: { state } },
          }),
        )
      ).data,
  });
}

function useInvalidateElevations(orgId: string) {
  const queryClient = useQueryClient();
  const invalidateDocuments = useInvalidateDocuments(orgId);
  return () =>
    Promise.all([
      queryClient.invalidateQueries({ queryKey: ["org", orgId, "elevations"] }),
      queryClient.invalidateQueries({ queryKey: dkeys.review(orgId) }),
      invalidateDocuments(),
    ]);
}

export function useCreateElevation(orgId: string) {
  const invalidate = useInvalidateElevations(orgId);
  return useMutation({
    mutationFn: async (body: Schemas["ElevationCreate"]) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/elevations", {
            params: { path: { org_id: orgId } },
            body,
          }),
        )
      ).data,
    onSuccess: invalidate,
  });
}

export function useRevokeElevation(orgId: string) {
  const invalidate = useInvalidateElevations(orgId);
  return useMutation({
    mutationFn: async (id: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/elevations/{elevation_id}", {
          params: { path: { org_id: orgId, elevation_id: id } },
        }),
      ),
    onSuccess: invalidate,
  });
}

export function useAccessReview(orgId: string, enabled: boolean) {
  return useQuery({
    queryKey: dkeys.review(orgId),
    enabled,
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/access-review", {
            params: { path: { org_id: orgId } },
          }),
        )
      ).data,
  });
}

/* --- processing ------------------------------------------------------------------- */

export function useProcessing(orgId: string, id: string, versionId: string, enabled: boolean) {
  return useQuery({
    queryKey: dkeys.processing(orgId, id, versionId),
    enabled,
    refetchInterval: (query) => (query.state.data && IN_FLIGHT.includes(query.state.data.status) ? 2000 : false),
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/documents/{document_id}/versions/{version_id}/processing", {
            params: { path: { org_id: orgId, document_id: id, version_id: versionId } },
          }),
        )
      ).data,
  });
}

export function useReprocess(orgId: string, id: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (versionId: string) =>
      call(
        api.POST("/api/v1/orgs/{org_id}/documents/{document_id}/versions/{version_id}/reprocess", {
          params: { path: { org_id: orgId, document_id: id, version_id: versionId } },
        }),
      ),
    onSuccess: () =>
      Promise.all([
        queryClient.invalidateQueries({ queryKey: dkeys.versions(orgId, id) }),
        queryClient.invalidateQueries({ queryKey: ["org", orgId, "document", id, "processing"] }),
        queryClient.invalidateQueries({ queryKey: ["org", orgId, "documents"] }),
      ]),
  });
}
