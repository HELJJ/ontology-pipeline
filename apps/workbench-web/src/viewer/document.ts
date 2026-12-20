import type { PDFDocumentLoadingTask } from "pdfjs-dist";
import worker from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url";
import { reactive } from "vue";
import { root } from "../contract";

function open(id: string) {
  let task: PDFDocumentLoadingTask | undefined;
  let disposed = false;
  async function start() {
    // Keep the reader and local fallback usable even if the PDF module fails.
    const { getDocument, GlobalWorkerOptions } =
      await import("pdfjs-dist/legacy/build/pdf.mjs");
    if (disposed) throw Error("已关闭文档");
    GlobalWorkerOptions.workerSrc = worker;
    const base = new URL(import.meta.env.BASE_URL, location.href);
    task = getDocument({
      url: root + "/" + id + "/pdf",
      cMapUrl: new URL("cmaps/", base).href,
      cMapPacked: true,
      standardFontDataUrl: new URL("standard_fonts/", base).href,
      wasmUrl: new URL("wasm/", base).href,
      iccUrl: new URL("iccs/", base).href,
    });
    return task.promise;
  }
  return {
    pdf: start(),
    close() {
      disposed = true;
      void task?.destroy().catch(() => {});
    },
    view: reactive({ zoom: 100, rotation: 0, source: "mineru", boxes: true }),
    users: 0,
    timer: 0,
  };
}

const documents = new Map<string, ReturnType<typeof open>>();
export function acquire(id: string, retry = false) {
  const previous = documents.get(id);
  const entry = !retry && previous ? previous : open(id);
  if (retry && previous) Object.assign(entry.view, previous.view);
  documents.set(id, entry);
  clearTimeout(entry.timer);
  entry.users++;
  return {
    pdf: entry.pdf,
    view: entry.view,
    release() {
      if (--entry.users) return;
      entry.timer = window.setTimeout(() => {
        if (documents.get(id) === entry) documents.delete(id);
        entry.close();
      }, 15000);
    },
  };
}
