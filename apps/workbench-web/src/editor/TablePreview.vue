<script setup lang="ts">
import { computed } from "vue";
const props = defineProps<{ content: string }>();
// Preview pipe tables as plain text. Never render supplied HTML.
const isHtml = computed(() => /<table\b/i.test(props.content));
const rows = computed(() => {
  const lines = props.content.trim().split(/\r?\n/);
  if (lines.length < 2 || !lines[0].includes("|")) return [];
  const cells = lines.map((line) =>
    line
      .trim()
      .replace(/^\|/, "")
      .replace(/(?<!\\)\|$/, "")
      .split(/(?<!\\)\|/)
      .map((cell) => cell.trim().replace(/\\\|/g, "|")),
  );
  if (
    !cells[1].every((cell) => /^:?-+:?$/.test(cell)) ||
    cells.some((row) => row.length !== cells[0].length)
  )
    return [];
  return [cells[0], ...cells.slice(2)];
});
</script>
<template>
  <div v-if="rows.length" class="preview">
    <table aria-label="Markdown 表格预览">
      <thead>
        <tr>
          <th v-for="(cell, i) in rows[0]" :key="i">{{ cell }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(row, j) in rows.slice(1)" :key="j">
          <td v-for="(cell, i) in row" :key="i">{{ cell }}</td>
        </tr>
      </tbody>
    </table>
  </div>
  <small v-else>{{
    isHtml
      ? "HTML 表格仅显示源码"
      : "Markdown 表格需包含表头、分隔行，且各行列数一致"
  }}</small>
</template>
<style scoped>
.preview {
  overflow: auto;
  max-height: 240px;
}
table {
  border-collapse: collapse;
  font-size: 13px;
  width: 100%;
}
th,
td {
  border: 1px solid #dae3ef;
  padding: 5px 8px;
  min-width: 6em;
}
th {
  background: #edf4ff;
}
</style>
