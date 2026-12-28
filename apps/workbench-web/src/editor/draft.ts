import type { API } from "../contract";

export type Block = API["Block"];
export type Draft = { base: Block; value: Block; version: number };
export const labels = {
  content: "正文",
  type: "类型",
  level: "层级",
  excluded: "剔除状态",
};

type BlockEdit = Exclude<API["Patch"]["edits"][number], API["Structure"]>;

export function changes({ base, value }: Draft): BlockEdit[] {
  const block_id = base.id;
  const edits: BlockEdit[] = [];
  if (base.content !== value.content)
    edits.push({ block_id, field: "content", value: value.content });
  if (base.type !== value.type)
    edits.push({ block_id, field: "type", value: value.type });
  if ((base.level ?? null) !== (value.level ?? null))
    edits.push({ block_id, field: "level", value: value.level ?? null });
  if (base.excluded !== value.excluded)
    edits.push({ block_id, field: "excluded", value: value.excluded });
  return edits;
}

// Reapply only locally changed fields, keeping other server edits intact.
export function merge(draft: Draft, block: Block, version: number): Draft {
  const value = { ...block };
  for (const edit of changes(draft))
    Object.assign(value, { [edit.field]: edit.value });
  return { base: { ...block }, value, version };
}

export function display(value: string | number | boolean | null | undefined) {
  if (typeof value === "boolean") return value ? "已剔除" : "保留";
  return value == null ? "未设置" : value === "" ? "（空）" : String(value);
}
