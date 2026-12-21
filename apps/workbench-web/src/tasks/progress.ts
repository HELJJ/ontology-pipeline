import type { API } from "../contract";

export type Task = API["ParseTask"];
export type Action = API["TaskAction"]["action"];
export const stages = {
  queued: "排队中",
  submitting: "提交中",
  running: "远端解析中",
  recovering: "恢复中",
  cancelling: "等待取消确认",
  cancelled: "已取消",
  succeeded: "已完成",
  failed: "失败",
} satisfies Record<Task["status"], string>;

export function terminal(status: Task["status"]) {
  return ["succeeded", "failed", "cancelled"].includes(status);
}

export function actions(status: Task["status"], task?: Task): Action[] {
  if (
    status === "failed" &&
    task &&
    (task.error?.includes("未确认") ||
      (!task.attempts.at(-1)?.remote_id && task.error !== "无法读取原件"))
  )
    return ["recover"];
  if (status === "failed") return ["recover", "retry"];
  if (status === "cancelled") return ["retry"];
  if (status === "succeeded" || status === "cancelling") return [];
  return ["cancel"];
}

export function elapsed(start: string | number, end: string | number) {
  const ms = new Date(end).getTime() - new Date(start).getTime();
  if (!Number.isFinite(ms) || ms < 0) return "—";
  const s = Math.floor(ms / 1000);
  const h = Math.floor(s / 3600);
  return (
    (h ? h + " 小时 " : "") +
    (s >= 60 ? (Math.floor(s / 60) % 60) + " 分 " : "") +
    (s % 60) +
    " 秒"
  );
}

export class HttpError extends Error {
  status: number;
  constructor(status: number, detail: string) {
    super(`HTTP ${status} · ${detail}`);
    this.status = status;
  }
}

export async function request<T>(
  url: string,
  signal: AbortSignal,
  body?: API["TaskAction"],
): Promise<T> {
  const response = await fetch(url, {
    signal: AbortSignal.any([signal, AbortSignal.timeout(20000)]),
    ...(body && {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    throw new HttpError(
      response.status,
      typeof data?.detail === "string" ? data.detail : response.statusText,
    );
  }
  return response.json();
}

export function taskQuery(
  batch: string,
  doc: string,
  offset: number,
  limit: number,
) {
  const q = new URLSearchParams({
    offset: String(offset),
    limit: String(limit),
  });
  if (batch) q.set("batch_id", batch);
  if (doc) q.set("document_id", doc);
  return "/tasks?" + q;
}

export function singleScope(
  batchSize: number | undefined,
  hasDocument: boolean,
  total: number,
) {
  return (
    total === 1 && (batchSize === undefined ? hasDocument : batchSize === 1)
  );
}
