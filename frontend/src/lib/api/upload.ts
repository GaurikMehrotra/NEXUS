import { env } from "@/lib/env";

import {
  ApiProblemError,
  ApiUnreachableError,
  currentAccessToken,
  reportUnauthorized,
  type ProblemBody,
} from "./client";

export interface UploadOptions {
  path: string;
  file: File;
  fields?: Record<string, string>;
  onProgress?: (fraction: number) => void;
  signal?: AbortSignal;
}

/**
 * Multipart upload with progress. `fetch` cannot report upload progress, so this uses
 * XMLHttpRequest; errors are the same typed errors as the rest of the client.
 */
export async function uploadWithProgress<T>({
  path,
  file,
  fields = {},
  onProgress,
  signal,
}: UploadOptions): Promise<T> {
  const token = await currentAccessToken();
  return new Promise<T>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${env.NEXT_PUBLIC_API_BASE_URL}${path}`);
    if (token) xhr.setRequestHeader("Authorization", `Bearer ${token}`);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(event.loaded / event.total);
    };
    xhr.onerror = () => reject(new ApiUnreachableError(new Error("network error")));
    xhr.onabort = () => reject(new DOMException("Upload cancelled", "AbortError"));
    xhr.onload = () => {
      let body: unknown;
      try {
        body = xhr.responseText ? JSON.parse(xhr.responseText) : undefined;
      } catch {
        body = undefined;
      }
      if (xhr.status >= 200 && xhr.status < 300) {
        onProgress?.(1);
        resolve(body as T);
        return;
      }
      if (xhr.status === 401 && token) reportUnauthorized();
      reject(new ApiProblemError(xhr.status, xhr.getResponseHeader("x-request-id"), body as ProblemBody | undefined));
    };
    signal?.addEventListener("abort", () => xhr.abort(), { once: true });
    const form = new FormData();
    for (const [key, value] of Object.entries(fields)) form.append(key, value);
    form.append("file", file);
    xhr.send(form);
  });
}
