import type { components } from "./schema";
export type API = components["schemas"];
export type Focus = { page: number; blockId: string | null };
export type PanelProps = {
  doc: API["Summary"];
  page: API["Page"];
  selected: string | null;
};
export type ViewerEvents = { select: [focus: Focus] };
export type EditorProps = PanelProps & {
  busy: boolean;
  issues: API["Issue"][];
  readonly: boolean;
};
export type EditorEvents = ViewerEvents & {
  save: [patch: API["Patch"]];
  review: [transition: API["Transition"]];
  recompute: [command: API["Command"]];
  waiver: [command: API["WaiverCommand"]];
  revokeWaiver: [command: API["RevokeWaiver"]];
  dirty: [value: boolean];
};
export const root = "/api/v1/documents";
export async function read<T>(path: string): Promise<T> {
  const r = await fetch(root + path);
  if (!r.ok) throw Error(String(r.status));
  return r.json();
}
export const reviews = {
  pending: "待审核",
  in_review: "审核中",
  changes_requested: "待修订",
  approved: "已审核",
};
export const gates = { block: "阻断", pass: "放行", review: "待复核" };

export const apiRoot = "/api/v1";
export type { paths } from "./schema";

export function pdfBatch(files: readonly File[]): FormData {
  const form = new FormData();
  for (const file of files) form.append("files", file);
  return form;
}
