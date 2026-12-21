<script setup lang="ts">
import { elapsed, stages, terminal, type Task } from "./progress";
defineProps<{
  task: Task;
  now: number;
  observations: { at: number; status: Task["status"] }[];
}>();
const time = (at: string | number) => new Date(at).toLocaleString();
</script>
<template>
  <p v-if="task.error" role="alert">{{ task.error }}</p>
  <p v-if="task.status === 'cancelling'">取消请求已发出，等待服务端确认。</p>
  <dl>
    <dt>任务</dt>
    <dd>{{ task.id }} · 修订 {{ task.revision }}</dd>
    <dt>文档</dt>
    <dd>{{ task.document_id }}</dd>
    <dt>解析路由</dt>
    <dd>
      {{ task.route.requested === "auto" ? "自动选择" : "手动指定" }} →
      {{ task.route.engine }} · 整份 PDF · {{ task.route.policy }}<br />{{
        task.route.reason
      }}
    </dd>
    <dt>创建时间</dt>
    <dd>{{ time(task.created_at) }}</dd>
    <dt>最近更新</dt>
    <dd>{{ time(task.updated_at) }}</dd>
    <dt>总耗时</dt>
    <dd>
      {{
        elapsed(task.created_at, terminal(task.status) ? task.updated_at : now)
      }}
    </dd>
  </dl>
  <h3>尝试日志</h3>
  <p v-if="!task.attempts.length">暂无尝试记录</p>
  <section v-for="a in task.attempts" :key="a.number">
    <strong>第 {{ a.number }} 次 · {{ stages[a.status] }}</strong>
    <span v-if="a.progress != null"> · 远端报告 {{ a.progress }}%</span>
    <p>
      {{ time(a.started_at) }} →
      {{ a.finished_at ? time(a.finished_at) : "未记录结束时间" }}
      <template v-if="a.finished_at || !terminal(a.status)">
        · {{ elapsed(a.started_at, a.finished_at ?? now) }}</template
      >
    </p>
    <div>远端 ID　{{ a.remote_id || "未返回" }}</div>
    <p v-if="a.error" role="alert">{{ a.error }}</p>
  </section>
  <h3>阶段日志 · 本页观测</h3>
  <p>仅统计打开详情后轮询观察到的时长，可能遗漏短阶段。</p>
  <div v-for="(o, i) in observations" :key="o.at">
    {{ time(o.at) }} · {{ stages[o.status] }}
    <template v-if="!terminal(o.status)">
      · {{ elapsed(o.at, observations[i + 1]?.at ?? now) }}</template
    >
  </div>
</template>
<style scoped>
dl {
  display: grid;
  grid-template-columns: 5em 1fr;
  gap: 8px;
}
dt,
p {
  color: #566881;
}
dd {
  margin: 0;
}
h3 {
  font-size: 15px;
  margin: 18px 0 8px;
}
section {
  border-left: 3px solid #cfddf9;
  padding: 8px 12px;
  margin: 6px 0;
  background: #f7f9fc;
}
p {
  margin: 6px 0;
}
[role="alert"] {
  color: #b42318;
  white-space: pre-wrap;
}
</style>
