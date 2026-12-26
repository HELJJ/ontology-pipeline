import type { API } from "./contract";
export const writable = import.meta.env.VITE_WB_WRITABLE === "1";
export const purposes = { terms: "术语", rag: "RAG", cq: "CQ" };
export const fresh = (d: API["Summary"]) => d.version === d.gate_version;
export const quality = { FAILED: "失败", PASS: "通过", WARNING: "警告" };
