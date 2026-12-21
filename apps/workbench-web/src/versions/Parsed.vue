<script setup lang="ts">
import { computed, ref, watch } from "vue";
import type { API } from "../contract";
import RichText from "../editor/RichText.vue";
import TablePreview from "../editor/TablePreview.vue";
import { category } from "../viewer/geometry";

const props = defineProps<{
  blocks: API["ReadingBlock"][];
  selected: number | null;
  base: string;
}>();
defineEmits<{ select: [index: number] }>();
const raw = ref(false);
const pane = ref<HTMLElement>();
const items = computed(() =>
  props.blocks.map((entry) => ({
    entry,
    block: raw.value ? entry.original : (entry.revised ?? entry.original),
  })),
);
watch(
  () => props.selected,
  () =>
    pane.value?.querySelector(".focused")?.scrollIntoView({ block: "nearest" }),
  { flush: "post" },
);
</script>
<template>
  <section>
    <div class="bar">
      <b>MinerU · {{ items.length }} 块</b>
      <label><input type="checkbox" v-model="raw" /> 只看原解析</label>
      <span class="hint">点击内容定位原件</span>
    </div>
    <div ref="pane" class="blocks">
      <p v-if="!items.length">本页无解析块，请核对原件。</p>
      <div
        v-for="({ entry, block }, i) in items"
        :key="block.id"
        tabindex="0"
        role="button"
        :class="{ focused: i === selected }"
        @click="$emit('select', i)"
        @keydown.enter.prevent="$emit('select', i)"
        @keydown.space.prevent="$emit('select', i)"
      >
        <small
          >{{ category(block.type) }} · {{ block.path }}
          <strong v-if="entry.revised && !raw">{{
            block.excluded ? "已排除" : "已修订"
          }}</strong>
          <span v-if="!block.bbox">无定位框</span>
        </small>
        <p v-for="caption in entry.captions" :key="caption">{{ caption }}</p>
        <TablePreview
          v-if="block.type === 'table' && block.content"
          :content="block.content"
        />
        <template v-else>
          <img
            v-if="entry.image && block.type !== 'equation'"
            :src="base + '/images/' + i"
            loading="lazy"
            alt="解析插图，若加载失败请对照原件"
          />
          <component
            :is="block.type.endsWith('_title') ? 'h3' : 'p'"
            v-if="block.content"
          >
            <RichText
              :text="block.content"
              :display="block.type === 'equation'"
            />
          </component>
          <span v-else-if="!entry.image">无解析文本</span>
        </template>
        <p v-for="note in entry.footnotes" :key="note">{{ note }}</p>
      </div>
    </div>
  </section>
</template>
<style scoped>
.blocks {
  overflow: auto;
  flex: 1;
  line-height: 1.8;
  overflow-wrap: anywhere;
}
.blocks div[role] {
  padding: 8px 12px;
  border-left: 3px solid transparent;
  cursor: pointer;
}
.blocks div:hover,
.blocks div.focused {
  background: #edf4ff;
  border-color: #2864ff;
}
small {
  color: #617597;
}
strong {
  color: #1555af;
}
p,
h3 {
  margin: 4px 0;
  white-space: pre-wrap;
}
img {
  max-width: 100%;
  display: block;
}
</style>
