import type { API } from "../contract";

export function sizeLabel(n: number) {
  return n < 1024
    ? n + " B"
    : n < 1048576
      ? (n / 1024).toFixed(1) + " KB"
      : (n / 1048576).toFixed(1) + " MB";
}

// Read one file at a time. The server still validates and deduplicates across batches.
export async function fingerprint(
  file: File,
  seen?: ReadonlySet<string | undefined>,
) {
  if (!/\.pdf$/i.test(file.name)) throw Error("仅支持 PDF 文件");
  if (!file.size) throw Error("空文件");
  if (!(await file.slice(0, 1024).text()).includes("%PDF-"))
    throw Error("缺少 PDF 标识");
  const digest = await crypto.subtle.digest(
    "SHA-256",
    await file.arrayBuffer(),
  );
  const id = Array.from(new Uint8Array(digest), (b) =>
    b.toString(16).padStart(2, "0"),
  ).join("");
  if (seen?.has(id)) throw Error("本次已选择相同内容，请勿重复添加");
  return id;
}

export type TaskResults = Record<string, { error?: string }>;
export type Engine = API["ParseRequest"]["engine"];
export function requests(
  batch: API["Batch"],
  selected: Set<string>,
  engine: Engine,
  rerun: boolean,
) {
  const ids = new Set<string>();
  for (const item of batch.items) {
    const id = item.document_id;
    if (
      id &&
      selected.has(id) &&
      (item.disposition === "created" ||
        (rerun && item.disposition === "duplicate"))
    )
      ids.add(id);
  }
  return Array.from(
    ids,
    (document_id) =>
      ({
        document_id,
        batch_id: batch.id,
        engine,
      }) satisfies API["ParseRequest"],
  );
}
