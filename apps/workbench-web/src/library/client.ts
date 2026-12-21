import { apiRoot, pdfBatch, type API, type paths } from "../contract";
import { writable } from "../workbench";

function failure(status: number, body?: { detail?: unknown } | null) {
  const detail =
    typeof body?.detail === "string"
      ? body.detail
      : status === 413
        ? "上传超限，请分批提交"
        : status === 422
          ? "输入无效"
          : "请求失败";
  return Error(detail + "（HTTP " + status + "）");
}
export function message(e: unknown) {
  return e instanceof Error && !(e instanceof TypeError)
    ? e.message
    : "本地服务连接失败，请检查后重试";
}
async function json<T>(path: string, init: RequestInit): Promise<T> {
  const res = await fetch(apiRoot + path, init);
  if (!res.ok) throw failure(res.status, await res.json().catch(() => null));
  return res.json();
}

type AssetQuery = NonNullable<
  paths["/api/v1/assets"]["get"]["parameters"]["query"]
>;
type ReviewQuery = NonNullable<
  paths["/api/v1/documents"]["get"]["parameters"]["query"]
>;
function params(query: AssetQuery | ReviewQuery) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(query))
    if (v != null) p.set(k, String(v));
  return "?" + p;
}
export const assets = (q: AssetQuery, signal: AbortSignal) =>
  json<API["AssetList"]>("/assets" + params(q), { signal });
export const asset = (id: string, signal: AbortSignal) =>
  json<API["Asset"]>("/assets/" + id, { signal });
export const reports = (q: ReviewQuery, signal: AbortSignal) =>
  json<API["Queue"]>("/documents" + params(q), { signal });

export async function createTask(body: API["ParseRequest"]) {
  if (!writable) throw Error("只读模式");
  return json<API["ParseTask"]>("/tasks", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(60000),
  });
}

export function upload(files: File[], progress: (percent: number) => void) {
  return new Promise<API["Batch"]>((resolve, reject) => {
    if (!writable) return reject(Error("只读模式"));
    const xhr = new XMLHttpRequest();
    xhr.open("POST", apiRoot + "/batches");
    xhr.responseType = "json";
    xhr.timeout = 600000;
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && e.total)
        progress(Math.floor((100 * e.loaded) / e.total));
    };
    xhr.onerror = xhr.ontimeout = () =>
      reject(Error("传输中断，请先刷新文档库确认入库情况"));
    xhr.onload = () => {
      if (xhr.status !== 201) return reject(failure(xhr.status, xhr.response));
      if (!xhr.response?.id || xhr.response.items?.length !== files.length)
        return reject(Error("批次回执不完整，请刷新文档库核对"));
      resolve(xhr.response);
    };
    xhr.send(pdfBatch(files));
  });
}
