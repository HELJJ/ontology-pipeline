// W0 passes a URL string. PDF.js 6 requires an options object.
import { getDocument as load } from "pdfjs-dist/build/pdf.mjs";
export * from "pdfjs-dist/build/pdf.mjs";
export function getDocument(src: string | Parameters<typeof load>[0]) {
  return load(typeof src === "string" ? { url: src } : src);
}
