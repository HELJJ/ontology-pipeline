import type { API } from "../contract";
import type { PDFPageProxy } from "pdfjs-dist";

// W0 already converts MinerU and both Docling origins to top-left fractions.
// Use the displayed page when dimensions match, including ambiguous 180° pages.
export function intrinsicTurn(page: API["Page"], pdf: PDFPageProxy) {
  function matches(rotation: number) {
    const v = pdf.getViewport({ scale: 1, rotation });
    return (
      Math.abs(v.width - page.width_pt) <= 1 &&
      Math.abs(v.height - page.height_pt) <= 1
    );
  }
  if (matches(pdf.rotate)) return 0;
  if (matches(0)) return pdf.rotate;
  return null;
}

export function rectangle(box: API["Block"]["bbox"], turn: number) {
  if (!box) return null;
  let [l, t, r, b] = box.map((n) => Math.max(0, Math.min(1, n)));
  if (!(l < r && t < b)) return null;
  for (let i = 0; i < turn % 360; i += 90) [l, t, r, b] = [1 - b, l, 1 - t, r];
  return {
    left: l * 100 + "%",
    top: t * 100 + "%",
    width: (r - l) * 100 + "%",
    height: (b - t) * 100 + "%",
  };
}

export const colors = {
  正文: "#2471dc",
  标题: "#9146cc",
  表格: "#028261",
  图像: "#d46a00",
  公式: "#c33970",
  页眉页脚: "#64748b",
  其他: "#776642",
};
export function category(type: string): keyof typeof colors {
  if (/^(text|ref_text|aside_text|list_item|caption|paragraph)$/.test(type))
    return "正文";
  if (/^(section_header|.*_title|title)$/.test(type)) return "标题";
  if (type === "table") return "表格";
  if (/^(picture|image|chart)$/.test(type)) return "图像";
  if (/^(formula|equation)$/.test(type)) return "公式";
  if (/^(page_)?(header|footer|number|footnote)$/.test(type)) return "页眉页脚";
  return "其他";
}
