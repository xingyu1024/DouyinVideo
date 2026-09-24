<script setup>
/**
 * 任务详情抽屉：并发槽位 / 本次统计 / 实时日志。
 *
 * 从全局任务条或标题栏打开。放在抽屉里而不是常驻面板，
 * 是为了让主页保持"只有一个输入框"的样子。
 */
import { computed, watch } from "vue";
import { NDrawer, NDrawerContent, NProgress, NTabPane, NTabs } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import LogStream from "./LogStream.vue";
import { activeSlots, clearLogs, fmt, popOverlay, pushOverlay, task } from "../api";

const props = defineProps({ show: { type: Boolean, default: false } });
const emit = defineEmits(["update:show"]);

const visible = computed({
  get: () => props.show,
  set: (value) => emit("update:show", value),
});

// 关键：原生 WebContentsView 永远盖在 DOM 上，z-index 对它无效。
// 抽屉打开时必须把它挪到 1×1 角落，关掉再摆回来。
watch(
  () => props.show,
  (open) => {
    if (open) pushOverlay();
    else popOverlay();
  }
);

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
  <n-drawer v-model:show="visible" :width="620" placement="right">
    <n-drawer-content closable>
      <template #header>
        <div class="flex items-center gap-2">
          <AppIcon name="terminal" :size="16" />
          <span>任务详情</span>
        </div>
      </template>

      <n-tabs type="line" animated>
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
          <LogStream :lines="task.logs" height="440px" clearable @clear="clearLogs" />
        </n-tab-pane>
      </n-tabs>
    </n-drawer-content>
  </n-drawer>
</template>

<style scoped>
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
