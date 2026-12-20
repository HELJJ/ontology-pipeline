import { getDocument, GlobalWorkerOptions } from "pdfjs-dist";
import worker from "pdfjs-dist/build/pdf.worker.min.mjs?url";
import { reactive } from "vue";
import { root } from "../contract";

GlobalWorkerOptions.workerSrc = worker;

function open(id: string) {
  return {
    task: getDocument({
      url: root + "/" + id + "/pdf",
      cMapUrl: import.meta.env.BASE_URL + "cmaps/",
      cMapPacked: true,
      standardFontDataUrl: import.meta.env.BASE_URL + "standard_fonts/",
    }),
    view: reactive({ zoom: 100, rotation: 0, source: "mineru", boxes: true }),
    users: 0,
    timer: 0,
  };
}

// Workspace unmounts both panels while fetching a new physical page.
// Keep PDF.js's page cache and view controls alive across that gap.
const documents = new Map<string, ReturnType<typeof open>>();
export function acquire(id: string) {
  const entry = documents.get(id) ?? open(id);
  documents.set(id, entry);
  clearTimeout(entry.timer);
  entry.users++;
  entry.task.promise.catch(() => {
    if (documents.get(id) === entry) documents.delete(id);
  });
  return {
    pdf: entry.task.promise,
    view: entry.view,
    release() {
      if (--entry.users) return;
      entry.timer = window.setTimeout(() => {
        if (documents.get(id) === entry) documents.delete(id);
        void entry.task.destroy().catch(() => {});
      }, 15000);
    },
  };
}
