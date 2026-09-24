<script setup>
/**
 * 全局任务条。任务运行时常驻在标题栏下方，任何页面都能看见进度。
 *
 * 上一版进度只存在于下载页，用户切到别的页面就不知道任务跑到哪了 ——
 * 这条 32px 的细条就是修那个问题的（见 docs/UI重构方案V2.md §8.2）。
 */
import { computed } from "vue";
import { NButton, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { cancelTask, fmt, task } from "../api";

const emit = defineEmits(["detail"]);

const percent = computed(() => {
  const { completed, total } = task.progress;
  if (total > 0) return Math.min(100, Math.round((completed / total) * 100));
  // 采集阶段没有总数可算，用不确定态表达，不要假装是 0%
  return task.state === "finished" ? 100 : 0;
});

const label = computed(() => {
  const { completed, total, message } = task.progress;
  if (total > 0) return `${message || "下载中"} ${completed} / ${total}`;
  return message || task.detail || "正在准备…";
});

const indeterminate = computed(() => (task.progress.total || 0) === 0);
</script>

<template>
  <div class="taskbar" data-test="taskbar">
    <AppIcon name="download" :size="14" class="shrink-0" />

    <div class="min-w-[120px] flex-1">
      <n-progress
        type="line" :percentage="percent" :show-indicator="false"
        :height="4" :border-radius="2" :processing="indeterminate"
      />
    </div>

    <span class="clip max-w-[280px] t-aux t-mute">{{ label }}</span>
    <span class="mono t-aux">{{ percent }}%</span>

    <span class="h-3 w-px bg-line" />
    <span class="mono t-aux t-dim">{{ fmt.fmtSpeed(task.speed) }}</span>
    <span class="mono t-aux t-dim">{{ fmt.fmtDuration(task.elapsed) }}</span>

    <n-button quaternary size="tiny" @click="emit('detail')">详情</n-button>
    <n-button type="error" secondary size="tiny" @click="cancelTask">停止</n-button>
  </div>
</template>

<style scoped>
.taskbar {
  flex: none;
  height: var(--taskbar-h);
  display: flex;
  align-items: center;
  gap: var(--sp-md);
  padding: 0 var(--sp-lg);
  border-bottom: 1px solid var(--line);
  background: var(--bg-surface);
}
</style>
