<script setup lang="ts">
import { ref, watchPostEffect } from "vue";
import katex from "katex";
import "katex/dist/katex.min.css";
const props = defineProps<{ text: string; display?: boolean }>();
const host = ref<HTMLElement>();
watchPostEffect(() => {
  if (!host.value) return;
  const parts = props.display
    ? [props.text]
    : props.text.split(/(\$[^$\n]+\$)/g);
  const fragment = document.createDocumentFragment();
  for (const [i, part] of parts.entries()) {
    if (!props.display && i % 2 === 0) {
      fragment.append(part);
      continue;
    }
    const span = document.createElement("span");
    try {
      if (part.length > 8192) throw Error();
      katex.render(props.display ? part : part.slice(1, -1), span, {
        displayMode: !!props.display,
        trust: false,
        strict: "ignore",
        maxExpand: 500,
        maxSize: 20,
        throwOnError: true,
      });
    } catch {
      span.textContent = part;
      span.title = "公式未能排版，显示解析源码";
    }
    fragment.append(span);
  }
  host.value.replaceChildren(fragment);
});
</script>
<template><span ref="host" :class="{ formula: display }"></span></template>
<style scoped>
.formula {
  display: block;
  overflow: auto;
  font-size: 0.9em;
}
</style>
