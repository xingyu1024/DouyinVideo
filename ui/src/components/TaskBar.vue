<script setup>
/**
 * 全局任务条。任务运行时常驻在标题栏下方，任何页面都能看见进度。
 *
 * 上一版进度只存在于下载页，用户切到别的页面就不知道任务跑到哪了 ——
 * 这条细条就是修那个问题的（见 docs/界面.md §6）。
 *
 * 批量任务有两根条子：上面是整批（第几位主播 / 第几条清单），下面是当前
 * 这一步（这一位的第几个文件）。内核把它们分成 progress / step 两条通道发，
 * 这里才不必在两种粒度里二选一。
 *
 * 一个例外：「加入主页清单」那趟一个文件都不下，两根条子都会停在 0% 上，
 * 看着像卡死。这种趟次换成一行状态文字（见 stores/task.js 的 barsHidden）。
 */
import { computed } from "vue";
import { NButton, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { barsHidden, batchRow, cancelTask, fmt, task } from "../api";

const emit = defineEmits(["detail"]);

function percentOf(source) {
  const { completed, total } = source;
  if (total > 0) return Math.min(100, Math.round((completed / total) * 100));
  // 采集阶段没有总数可算，用不确定态表达，不要假装是 0%
  return task.state === "finished" ? 100 : 0;
}

function labelOf(source) {
  const { completed, total, message } = source;
  if (total > 0) return `${message || "下载中"} ${completed} / ${total}`;
  return message || task.detail || "正在准备…";
}

const stepPercent = computed(() => percentOf(task.step));
const stepLabel = computed(() => labelOf(task.step));
const stepIndeterminate = computed(() => (task.step.total || 0) === 0);

const batchPercent = computed(() => percentOf(task.progress));
const batchLabel = computed(() => labelOf(task.progress));
</script>

<template>
  <div class="taskbar" :class="{ tall: batchRow }" data-test="taskbar">
    <div v-if="barsHidden" class="bars plain" data-test="taskbar-plain">
      <AppIcon name="list" :size="13" />
      <span class="label t-aux" data-test="taskbar-step">{{ stepLabel }}</span>
    </div>
    <div v-else class="bars">
      <template v-if="batchRow">
        <AppIcon name="list" :size="13" class="t-mute" />
        <div class="track">
          <n-progress
            type="line" :percentage="batchPercent" :show-indicator="false"
            :height="4" :border-radius="2"
          />
        </div>
        <span class="label t-aux t-mute" data-test="taskbar-batch">{{ batchLabel }}</span>
        <span class="mono t-aux" data-test="taskbar-batch-pct">{{ batchPercent }}%</span>
      </template>

      <AppIcon name="download" :size="13" />
      <div class="track">
        <n-progress
          type="line" :percentage="stepPercent" :show-indicator="false"
          :height="4" :border-radius="2" :processing="stepIndeterminate"
        />
      </div>
      <span class="label t-aux t-mute" data-test="taskbar-step">{{ stepLabel }}</span>
      <span class="mono t-aux" data-test="taskbar-step-pct">{{ stepPercent }}%</span>
    </div>

    <span class="h-3 w-px bg-line" />
    <span v-if="!barsHidden" class="mono t-aux t-dim">{{ fmt.fmtSpeed(task.speed) }}</span>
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
.taskbar.tall {
  height: var(--taskbar-h-tall);
}

/* 两根条子共用一份列宽（图标 / 条 / 文字 / 百分比），上下才对得齐。 */
.bars {
  flex: 1;
  min-width: 0;
  display: grid;
  grid-template-columns: auto minmax(120px, 1fr) auto auto;
  align-items: center;
  column-gap: var(--sp-md);
  row-gap: 3px;
}
/* 建档那趟没有条子，也不必给百分比留列位。 */
.bars.plain {
  grid-template-columns: auto minmax(0, 1fr);
}
.track {
  min-width: 0;
}
.label {
  max-width: 280px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}
</style>
