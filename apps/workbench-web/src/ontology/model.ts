import type { API } from "../contract";
export type Doc = API["Summary"];
export type Stage = API["BuildInput"]["target"];
export type Cite = { release: API["OntologyRevision"]; unit_id: string };
export type Material = Cite & {
  purposes: string[];
  unit: {
    text: string;
    section_path: string[];
    sources: {
      physical_page: number;
      printed: string | null;
      block: string;
      evidence: { bbox: number[] };
    }[];
  };
};
export type Row = {
  id: string;
  evidence: Cite[];
  subject: string;
  predicate: string;
  object: string;
  label: string;
  definition: string;
  aliases: string[];
  question: string;
  term_ids: string[];
  severity: string;
  message: string;
  target: string;
  size: number;
  sha256: string;
};
export type Report = {
  outputs: {
    stage: Stage;
    items: Row[];
    checks?: string[];
    evidence?: Cite[];
  }[];
  materials: Material[];
  reports: {
    validation: "unverified" | "failed" | "passed";
    queries_executed: number;
    triples?: number;
    queries?: {
      question: string;
      answer: string;
      selection: string;
      query: { cq_id: string };
      answers: string[][];
    }[];
    terms?: { items: { id: string; category: string; method: string }[] };
    cq?: Record<
      string,
      { category: string; answer_type: string; anchor: string }[]
    >;
    blocked?: string;
    draft_calls?: string[];
    diagnostic?: Record<string, { status: string; source_count: number }>;
  };
};
export type Mode = "full" | "guided" | "module";
export type Build = {
  mode?: Mode | null;
  build_id: string;
  request: API["BuildInput"];
  percent: number;
  status: keyof typeof states;
  stage: Stage;
  attempt: number;
  completed: Stage[];
  error: string;
  updated_at: string;
  compatible: boolean;
  calls: { stage: Stage; model: string; count: number }[];
};
export type Overview = {
  deepseek_ready: boolean;
  handlers: Stage[];
  external: boolean;
  retrieval: boolean;
  builds: Build[];
};
export const names = {
  terms: "术语提取",
  cq: "CQ 提炼",
  tbox: "结构建模",
  abox: "实例抽取",
  validation: "验证报告",
  export: "版本导出",
};
export const states = {
  queued: "排队中",
  running: "构建中",
  waiting: "等待配置",
  failed: "执行失败",
  invalid: "验证未通过",
  succeeded: "已完成",
};
export const stages = Object.keys(names) as Stage[];
export function pipeline(target: Stage): Stage[] {
  return target === "cq" ? ["cq"] : stages.slice(0, stages.indexOf(target) + 1);
}
export function hasWaiver(d: Pick<Doc, "version" | "gate_version" | "result_sha256" | "waiver">) {
  const w = d.waiver;
  return Boolean(
    w &&
      d.version === d.gate_version &&
      w.version === d.version &&
      w.gate_version === d.gate_version &&
      w.result_sha256 === d.result_sha256,
  );
}
export function effectiveReleased(
  d: Doc,
  purpose: keyof API["Gate"],
): string[] {
  if (d.version !== d.gate_version) return [];
  if (d.quality !== "FAILED" && d.gate[purpose].decision === "pass")
    return d.gate[purpose].released;
  if (hasWaiver(d) && d.waiver!.purposes.includes(purpose))
    return d.waiver!.released[purpose] ?? [];
  return [];
}
export function joint(d: Doc) {
  const rag = new Set(effectiveReleased(d, "rag"));
  return effectiveReleased(d, "cq").filter((id) => rag.has(id)).length;
}
export function blocked(d: Doc) {
  if (d.review !== "approved") return "尚未批准";
  if (d.version !== d.gate_version) return "请重算质检";
  if (d.quality === "FAILED" && !hasWaiver(d)) return "质检失败";
  if (!effectiveReleased(d, "terms").length && !joint(d)) return "无可用单元";
  return "";
}
export function reason(docs: Doc[], stage: Stage) {
  if (!docs.length) return "请选择已批准的文档";
  for (const d of docs) {
    if (blocked(d)) return blocked(d);
    if (stage === "terms" && !effectiveReleased(d, "terms").length)
      return "所选文档的术语用途未放行";
    if (stage === "cq" && !joint(d)) return "所选文档缺少 RAG 与 CQ 双放行单元";
  }
  if (stage !== "cq" && !docs.some((d) => effectiveReleased(d, "terms").length))
    return "缺少术语放行，请补充已放行术语的文档";
  if (stage !== "terms" && !docs.some(joint))
    return "缺少 RAG 与 CQ 双放行单元";
  return "";
}
export const base = "/api/v1/ontology/builds";
export async function api<T>(
  url: string,
  body?: unknown,
  authorized = false,
): Promise<T> {
  const res = await fetch(
    url,
    body
      ? {
          method: "POST",
          redirect: "error",
          headers: {
            "Content-Type": "application/json",
            ...(authorized
              ? {
                  "X-Authorize": "deepseek-v4-pro-once",
                }
              : {}),
          },
          body: JSON.stringify(body),
        }
      : {},
  );
  if (!res.ok) {
    const data = await res.json().catch(() => null);
    throw Error(
      typeof data?.detail === "string" ? data.detail : "请求失败，请刷新后重试",
    );
  }
  return res.json();
}
export const citeKey = (c: Cite) => c.release.document_sha256 + "/" + c.unit_id;
export function concepts(rows: Row[]) {
  const classes = rows.filter(
    (r) => r.predicate === "rdf:type" && r.object === "owl:Class",
  );
  const ids = new Set(classes.map((r) => r.subject));
  const parents = new Map<string, string[]>();
  for (const r of rows)
    if (
      r.predicate === "rdfs:subClassOf" &&
      ids.has(r.object) &&
      ids.has(r.subject)
    )
      parents.set(r.subject, [...(parents.get(r.subject) ?? []), r.object]);
  const tree: { row: Row; depth: number }[] = [];
  const seen = new Set<string>();
  function visit(row: Row, depth: number) {
    if (seen.has(row.subject)) return;
    seen.add(row.subject);
    tree.push({ row, depth });
    for (const child of classes)
      if (parents.get(child.subject)?.includes(row.subject))
        visit(child, depth + 1);
  }
  classes.filter((r) => !parents.has(r.subject)).forEach((r) => visit(r, 0));
  classes.forEach((r) => visit(r, 0));
  return tree;
}
