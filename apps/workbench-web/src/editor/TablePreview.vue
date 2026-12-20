<script setup lang="ts">
import { computed } from "vue";
import { parseFragment, type DefaultTreeAdapterMap } from "parse5";
import RichText from "./RichText.vue";
const props = defineProps<{ content: string }>();
type Cell = { text: string; colspan: number; rowspan: number; head: boolean };
type Node = DefaultTreeAdapterMap["node"];
function plain(n: Node): string {
  if ("value" in n) return n.value;
  if (n.nodeName === "br") return "\n";
  return "childNodes" in n ? n.childNodes.map(plain).join("") : "";
}
function htmlRows(text: string) {
  // Parse into inert data. Only text and bounded positive spans reach Vue.
  const rows: Cell[][] = [];
  function visit(n: Node) {
    if (n.nodeName === "tr" && "childNodes" in n) {
      const row: Cell[] = [];
      for (const cell of n.childNodes) {
        if (!("attrs" in cell) || !["td", "th"].includes(cell.nodeName))
          continue;
        const span = (name: string) => {
          const v = Number(cell.attrs.find((a) => a.name === name)?.value);
          return Number.isInteger(v) && v > 0 && v <= 100 ? v : 1;
        };
        row.push({
          text: plain(cell),
          colspan: span("colspan"),
          rowspan: span("rowspan"),
          head: cell.nodeName === "th",
        });
      }
      if (row.length) rows.push(row);
    } else if ("childNodes" in n) n.childNodes.forEach(visit);
  }
  try {
    visit(parseFragment(text));
  } catch {
    return [];
  }
  return rows;
}
const rows = computed<Cell[][]>(() => {
  if (props.content.length > 200000) return [];
  if (/<table\b/i.test(props.content)) return htmlRows(props.content);
  const lines = props.content.trim().split(/\r?\n/);
  if (lines.length < 2 || !lines[0].includes("|")) return [];
  const cells = lines.map((line) =>
    line
      .trim()
      .replace(/^\|/, "")
      .replace(/(?<!\\)\|$/, "")
      .split(/(?<!\\)\|/)
      .map((c) => c.trim().replace(/\\\|/g, "|")),
  );
  if (
    !cells[1].every((c) => /^:?-+:?$/.test(c)) ||
    cells.some((r) => r.length !== cells[0].length)
  )
    return [];
  return [cells[0], ...cells.slice(2)].map((r, i) =>
    r.map((text) => ({ text, colspan: 1, rowspan: 1, head: i === 0 })),
  );
});
</script>
<template>
  <div v-if="rows.length" class="preview">
    <table aria-label="解析表格">
      <tbody>
        <tr v-for="(row, i) in rows" :key="i">
          <component
            v-for="(cell, j) in row"
            :key="j"
            :is="cell.head ? 'th' : 'td'"
            :colspan="cell.colspan"
            :rowspan="cell.rowspan"
          >
            <RichText :text="cell.text" />
          </component>
        </tr>
      </tbody>
    </table>
  </div>
  <div v-else>
    <small>无法识别表格结构，显示解析源码</small>
    <pre>{{ content }}</pre>
  </div>
</template>
<style scoped>
.preview {
  overflow: auto;
  max-width: 100%;
  margin: 8px 0;
}
table {
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
  line-height: 1.5;
}
td,
th {
  min-width: 4em;
  padding: 6px;
  border: 1px solid #becde2;
  text-align: center;
  white-space: pre-line;
}
th,
tr:first-child {
  background: #eef4fd;
  font-weight: 600;
}
pre {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
