"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, call, currentAccessToken, type Schemas } from "@/lib/api/client";
import { env } from "@/lib/env";

export type Message = Schemas["MessageOut"];
export type ConversationDetail = Schemas["ConversationDetail"];
export type Source = Schemas["SourceOut"];

const key = (orgId: string, id?: string) => ["org", orgId, "conversations", ...(id ? [id] : [])];

export function useConversations(orgId: string, q: string) {
  return useQuery({
    queryKey: [...key(orgId), { q }],
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/conversations", {
            params: { path: { org_id: orgId }, query: { q: q || undefined } },
          }),
        )
      ).data,
  });
}

export function useConversation(orgId: string, id: string | null) {
  return useQuery({
    queryKey: key(orgId, id ?? "none"),
    enabled: id !== null,
    queryFn: async () =>
      (
        await call(
          api.GET("/api/v1/orgs/{org_id}/conversations/{conversation_id}", {
            params: { path: { org_id: orgId, conversation_id: id as string } },
          }),
        )
      ).data,
  });
}

export function useCreateConversation(orgId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (title?: string) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/conversations", {
            params: { path: { org_id: orgId } },
            body: { title: title || undefined },
          }),
        )
      ).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: key(orgId) }),
  });
}

export function useRenameConversation(orgId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { id: string; title: string }) =>
      (
        await call(
          api.PATCH("/api/v1/orgs/{org_id}/conversations/{conversation_id}", {
            params: { path: { org_id: orgId, conversation_id: v.id } },
            body: { title: v.title },
          }),
        )
      ).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: key(orgId) }),
  });
}

export function useDeleteConversation(orgId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) =>
      call(
        api.DELETE("/api/v1/orgs/{org_id}/conversations/{conversation_id}", {
          params: { path: { org_id: orgId, conversation_id: id } },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(orgId) }),
  });
}

export function useFeedback(orgId: string, conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (v: { messageId: string; rating: "up" | "down"; category?: Schemas["FeedbackIn"]["category"] }) =>
      call(
        api.PUT("/api/v1/orgs/{org_id}/conversations/{conversation_id}/messages/{message_id}/feedback", {
          params: { path: { org_id: orgId, conversation_id: conversationId, message_id: v.messageId } },
          body: { rating: v.rating, category: v.category ?? null },
        }),
      ),
    onSuccess: () => qc.invalidateQueries({ queryKey: key(orgId, conversationId) }),
  });
}

export function useRegenerate(orgId: string, conversationId: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (messageId: string) =>
      (
        await call(
          api.POST("/api/v1/orgs/{org_id}/conversations/{conversation_id}/messages/{message_id}/regenerate", {
            params: { path: { org_id: orgId, conversation_id: conversationId, message_id: messageId } },
          }),
        )
      ).data,
    onSettled: () => qc.invalidateQueries({ queryKey: key(orgId, conversationId) }),
  });
}

export function useStop(orgId: string, conversationId: string) {
  return useMutation({
    mutationFn: async (messageId: string) =>
      call(
        api.POST("/api/v1/orgs/{org_id}/conversations/{conversation_id}/messages/{message_id}/stop", {
          params: { path: { org_id: orgId, conversation_id: conversationId, message_id: messageId } },
        }),
      ),
  });
}

export function useSource(orgId: string, conversationId: string, messageId: string, citationId: string | null) {
  return useQuery({
    queryKey: ["org", orgId, "source", citationId],
    enabled: citationId !== null,
    retry: false,
    queryFn: async () =>
      (
        await call(
          api.GET(
            "/api/v1/orgs/{org_id}/conversations/{conversation_id}/messages/{message_id}/citations/{citation_id}/source",
            {
              params: {
                path: {
                  org_id: orgId,
                  conversation_id: conversationId,
                  message_id: messageId,
                  citation_id: citationId as string,
                },
              },
            },
          ),
        )
      ).data,
  });
}

export interface AskHandlers {
  onMessageId: (id: string) => void;
  onStatus: (stage: string) => void;
}

/** Ask with server-sent events. The server sends the *validated* answer as the `final`
 *  event; no unvalidated model text is ever shown. */
export async function askStreaming(
  orgId: string,
  conversationId: string,
  question: string,
  handlers: AskHandlers,
  signal: AbortSignal,
): Promise<Message | null> {
  const token = await currentAccessToken();
  const response = await fetch(
    `${env.NEXT_PUBLIC_API_BASE_URL}/api/v1/orgs/${orgId}/conversations/${conversationId}/messages`,
    {
      method: "POST",
      signal,
      headers: { "content-type": "application/json", ...(token ? { authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify({ question, stream: true }),
    },
  );
  if (!response.ok || !response.body) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string };
    throw new Error(body.detail ?? `The request failed (HTTP ${response.status}).`);
  }
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let final: Message | null = null;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end = buffer.indexOf("\n\n");
    while (end >= 0) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const event = /^event: (.*)$/m.exec(block)?.[1];
      const data = /^data: (.*)$/m.exec(block)?.[1];
      if (event && data) {
        const parsed = JSON.parse(data);
        if (event === "message") handlers.onMessageId(parsed.id);
        else if (event === "status") handlers.onStatus(parsed.stage);
        else if (event === "final") final = parsed as Message;
        else if (event === "error") throw new Error(parsed.detail);
      }
      end = buffer.indexOf("\n\n");
    }
  }
  return final;
}
