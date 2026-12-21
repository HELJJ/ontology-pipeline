import { apiRoot, type API } from "../contract";
import { writable } from "../workbench";

export class RequestError extends Error {
  constructor(
    public status: number,
    detail: string,
  ) {
    super("HTTP " + status + " · " + detail);
  }
}

export async function request<T>(
  path: string,
  body?: API["ParseRequest"] | API["Activate"] | Record<string, never>,
  signal?: AbortSignal,
): Promise<T> {
  if (body && !writable) throw Error("本地只读，无法提交");
  const response = await fetch(apiRoot + path, {
    signal,
    ...(body
      ? {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        }
      : {}),
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new RequestError(
      response.status,
      typeof problem?.detail === "string"
        ? problem.detail
        : response.statusText,
    );
  }
  return response.json();
}

export async function neighbours(
  id: string,
  batch: string,
  q: string,
  signal: AbortSignal,
) {
  if (batch) {
    const data = await request<API["Batch"]>(
      "/batches/" + encodeURIComponent(batch),
      undefined,
      signal,
    );
    const ids = [
      ...new Set(
        data.items.flatMap((item) =>
          item.document_id ? [item.document_id] : [],
        ),
      ),
    ];
    const index = ids.indexOf(id);
    return index < 0 ? {} : { prev: ids[index - 1], next: ids[index + 1] };
  }
  let offset = 0;
  let prev: string | undefined;
  let found = false;
  do {
    const page = await request<API["AssetList"]>(
      "/assets?" +
        new URLSearchParams({ limit: "100", offset: String(offset), q }),
      undefined,
      signal,
    );
    for (const item of page.items) {
      if (found) return { prev, next: item.document_id };
      if (item.document_id === id) found = true;
      else prev = item.document_id;
    }
    offset += page.items.length;
    if (!page.items.length || offset >= page.total) break;
  } while (!signal.aborted);
  return found ? { prev } : {};
}
