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
 * 「加入主页清单」那趟根本不会走到这里——没东西可数，整条都由 AppShell 收起，
 * 判据在 stores/task.js 的 taskbarHidden。
 * 「检测更新」走到这里但只画一根：它没有文件可数（step 恒 0/0、速度恒 0 B/s），
 * 但有分母（第几位主播 / 共几位），所以收下载那根、留整批那根。
 */
import { computed } from "vue";
import { NButton, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import {
  authorQueueProgress, batchRow, cancelTask, fmt, progressOnly, task, taskbarTall,
} from "../api";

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

/*
 * 主页清单里连续点「采集这一位」时，内核会把它们逐个排进待跑队列。
 * 这里单独画队列消化进度：done 只表示"已经轮到"，不是这一位已经采完；
 * 当前这一位的真实下载进度仍由上面的整批/步骤两根条负责。
 */
const authorQueueHint = computed(() => {
  const { total, done } = authorQueueProgress.value;
  return `本批共 ${total} 位，已轮到 ${done} 位`;
});

/* 单主播队列已有专用进度，通用角标只统计其余任务，避免同一批显示两遍。 */
const otherQueued = computed(
  () => task.queued.filter((item) => item.name !== "home")
);

/** 排队项的悬停说明：角标只写得下"几项"，具体是哪些挂在 title 上。 */
const queuedHint = computed(
  () => "排队等待：" + otherQueued.value.map((item) => item.label).join("、")
);

/* 画哪几根：
   - 普通任务：整批那根按 batchRow 判断，下载那根恒画；
   - 「检测更新」：只有整批一根（第几位主播），下载那根与速度都不画 ——
     一个文件都没下，画出来只有 0% 和 0 B/s，看着像卡住。整批只有一位时
     batchRow 是假的，这里补一句"只画整批"，否则整条会是空的。 */
const showBatch = computed(
  () => batchRow.value || (progressOnly.value && task.running)
);
const showStep = computed(() => !progressOnly.value);
</script>

<template>
  <div class="taskbar" :class="{ tall: taskbarTall }" data-test="taskbar">
    <div class="bars">
      <template v-if="showBatch">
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

      <template v-if="showStep">
        <AppIcon name="download" :size="13" />
        <div class="track">
          <n-progress
            type="line" :percentage="stepPercent" :show-indicator="false"
            :height="4" :border-radius="2" :processing="stepIndeterminate"
          />
        </div>
        <span class="label t-aux t-mute" data-test="taskbar-step">{{ stepLabel }}</span>
        <span class="mono t-aux" data-test="taskbar-step-pct">{{ stepPercent }}%</span>
      </template>
    </div>

    <template v-if="showStep">
      <span class="h-3 w-px bg-line" />
      <span class="mono t-aux t-dim">{{ fmt.fmtSpeed(task.speed) }}</span>
    </template>
    <span class="mono t-aux t-dim">{{ fmt.fmtDuration(task.elapsed) }}</span>

    <span
      v-if="authorQueueProgress.total"
      class="author-queue"
      data-test="taskbar-author-queue"
      :title="authorQueueHint"
    >
      <AppIcon name="list" :size="12" />
      <span>待采集 {{ authorQueueProgress.pending }} 位</span>
      <span class="author-queue-track">
        <n-progress
          type="line" :percentage="authorQueueProgress.percent"
          :show-indicator="false" :height="4" :border-radius="2"
        />
      </span>
      <span class="mono">{{ authorQueueProgress.done }}/{{ authorQueueProgress.total }}</span>
    </span>

    <!-- 排队项：加入清单 / 检测更新 / 单个主播采集忙时会排进队列。
         没有这个角标，用户点完只会看到"没反应"，然后怀疑是不是没点上。 -->
    <span
      v-if="otherQueued.length" class="queued" data-test="taskbar-queued"
      :title="queuedHint"
    >
      <AppIcon name="time" :size="12" />
      排队 {{ otherQueued.length }}
    </span>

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
.track {
  min-width: 0;
}
.label {
  max-width: 280px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

/* 排队角标：它说的是"还有事没办"，颜色要比进度数字显眼一点，
   但不能抢"停止"按钮的注意力，所以只有文字提亮，不给底色。 */
.queued {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-2);
  cursor: default;
}

/* 主播队列：文字给"还剩几位"，短条给队列消化比例，比例到 100% 表示
   本批已全部轮到，不代表最后一位已经下载完。 */
.author-queue {
  flex: none;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-2);
  cursor: default;
}
.author-queue-track {
  width: 64px;
  flex: none;
}
</style>
