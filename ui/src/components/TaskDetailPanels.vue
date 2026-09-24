<script setup>
/**
 * 任务详情正文：下载中 / 本次统计 / 实时日志。
 *
 * 抽成独立组件是因为它有两处宿主：
 *   ① 标题栏「任务详情」打开的 620px 全高抽屉；
 *   ② 内嵌浏览器面板下方那条（任务运行中时随浏览器一起带出）。
 * 两处差别只有"日志区是填满剩余高度还是用固定高度"，所以只留一个 fill 开关。
 *
 * 注意：这里不碰原生视图。把视图挪到 1×1 角落是宿主的事 —— 抽屉会盖住视图
 * 才需要挪，而嵌在浏览器下方时两者是上下相邻的，挪了反而看不到页面。
 */
import { NProgress, NTabPane, NTabs } from "naive-ui";
import LogStream from "./LogStream.vue";
import { activeSlots, clearLogs, fmt, task } from "../api";

defineProps({ fill: { type: Boolean, default: false } });

const METRICS = [
  { key: "success", label: "成功", tone: "ok" },
  { key: "failed", label: "失败", tone: "err" },
  { key: "skipped", label: "跳过", tone: "" },
  { key: "total", label: "任务数", tone: "" },
];

function metric(key) {
  return Number(task.stats[key] || 0);
}

function slotPercent(item) {
  if (!item.size) return item.ok === false ? 100 : 0;
  return Math.min(100, Math.round(((item.done || 0) / item.size) * 100));
}
</script>

<template>
  <n-tabs type="line" animated class="detail-tabs">
    <n-tab-pane name="slots" tab="下载中">
      <div v-if="!activeSlots.length" class="empty">当前没有正在下载的文件</div>
      <div v-for="item in activeSlots" :key="item.slot" class="slot-row">
        <div class="flex items-center gap-2">
          <span class="w-6 shrink-0 t-aux t-dim mono">#{{ item.slot }}</span>
          <span class="clip min-w-0 flex-1 t-body">{{ item.title }}</span>
          <span class="mono shrink-0 t-aux t-dim">
            {{ fmt.fmtBytes(item.done) }} / {{ fmt.fmtBytes(item.size) }}
          </span>
        </div>
        <n-progress
          type="line" :percentage="slotPercent(item)" :show-indicator="false"
          :height="4" :border-radius="2"
          :status="item.ok === false ? 'error' : item.ok === true ? 'success' : 'default'"
        />
        <div v-if="item.error" class="t-aux" :style="{ color: 'var(--err)' }">
          {{ item.error }}
        </div>
      </div>
    </n-tab-pane>

    <n-tab-pane name="stats" tab="本次统计">
      <div class="metrics">
        <div v-for="item in METRICS" :key="item.key" class="metric">
          <div class="metric-label">{{ item.label }}</div>
          <div class="metric-value" :class="item.tone ? `v-${item.tone}` : ''">
            {{ metric(item.key) }}
          </div>
        </div>
      </div>
      <div class="rows">
        <div class="row">
          <span class="t-dim">已下载体积</span>
          <b class="mono">{{ fmt.fmtBytes(task.stats.bytes) }}</b>
        </div>
        <div class="row">
          <span class="t-dim">已用时</span>
          <b class="mono">{{ fmt.fmtDuration(task.elapsed) }}</b>
        </div>
        <div class="row">
          <span class="t-dim">当前状态</span>
          <b>{{ task.label || "—" }}</b>
        </div>
      </div>
      <p v-if="task.detail" class="mt-4 t-aux t-mute">{{ task.detail }}</p>
    </n-tab-pane>

    <n-tab-pane name="logs" tab="实时日志">
      <LogStream
        :lines="task.logs" :fill="fill" :height="fill ? undefined : '440px'"
        clearable @clear="clearLogs"
      />
    </n-tab-pane>
  </n-tabs>
</template>

<style scoped>
/* n-tab-pane 默认没有 flex 布局，手动加上让内容能填满 tabs 高度。
   与记录页的 .tabs 同一套写法。 */
.detail-tabs {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}
.detail-tabs :deep(.n-tabs-pane-wrapper) {
  flex: 1;
  min-height: 0;
}
.detail-tabs :deep(.n-tab-pane) {
  height: 100%;
  display: flex;
  flex-direction: column;
  min-height: 0;
}
.empty {
  padding: 48px 0;
  text-align: center;
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.slot-row {
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
  padding: var(--sp-sm) 0;
  border-bottom: 1px solid var(--line);
}
.metrics {
  display: grid;
  grid-template-columns: repeat(4, 1fr);
  gap: var(--sp-md);
  padding-bottom: var(--sp-md);
}
.metric {
  padding: var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
.metric-label {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.metric-value {
  margin-top: 2px;
  font-size: var(--fs-h2);
  font-weight: var(--fw-semibold);
}
.v-ok {
  color: var(--ok);
}
.v-err {
  color: var(--err);
}
.rows {
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
}
.row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: var(--fs-aux);
}
</style>
