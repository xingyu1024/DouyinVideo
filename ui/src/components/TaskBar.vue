<script setup>
/**
 * 底部走带条（transport bar）。
 *
 * 它从标题栏下面搬到了窗口下沿，不只是换个位置：
 *   - 顶部那条是"网页通知栏"的位置，压在主内容上面，每次出现都把表格往下顶一截；
 *   - 下沿是播控台的位置——走带、仪表、停止键本来就该在拇指够得着的地方，
 *     而且它压着窗口边界，出现与消失都不推动内容区，表格不会再跳。
 *
 * 三段读法从左到右是**做什么 → 走到哪 → 多快**：
 *   走带头   当前任务名，配唯一的青色 live 点（辅助青在这套系统里只表"正在运行"）；
 *   两根轨   上面整批（第几位主播 / 共几位），下面当前这一步（第几个文件）——
 *            内核本来就是两条通道发的，这里才不必在两种粒度里二选一；
 *   仪表     速率与已用时间码，走 Bahnschrift 等宽数字，跳动时不会把版面顶宽。
 *
 * 「加入主页清单」那趟根本不会走到这里——没东西可数，整条都由 AppShell 收起，
 * 判据在 stores/task.js 的 taskbarHidden。
 * 「检测更新」走到这里但只画一根：它没有文件可数（step 恒 0/0、速度恒 0 B/s），
 * 但有分母（第几位主播 / 共几位），所以收下载那根、留整批那根。
 *
 * 停靠面板让开的是这条的**高度**：AppShell 把它注入成 --dock-bottom，
 * 判据与这里的 :class="{ tall }" 必须读同一个 computed（见 stores/task.js）。
 */
import { computed } from "vue";
import { NButton, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import BorderBeam from "./inspira/BorderBeam.vue";
import {
  batchRow, cancelTask, fmt, progressOnly, task, taskbarTall,
} from "../api";
import { fmtTimecode } from "../utils/format";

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

/** 走带头：任务名优先，没有名字就说这一步在干什么。 */
const headLabel = computed(() => task.label || task.detail || "正在准备…");

const timecode = computed(() => fmtTimecode(task.elapsed));

/*
 * 当前正在跑单个主播时，左侧整批轨已经包含"当前 + 待跑"的主播数，
 * 通用角标不再重复列 home；如果当前跑的是整批或短任务，home 仍留在
 * 通用角标里，用户连续点行内采集时至少能看到"确实排进去了"。
 */
const visibleQueued = computed(
  () => task.queued.filter((item) => !(item.name === "home" && task.mode === "home"))
);

/** 排队项的悬停说明：角标只写得下"几项"，具体是哪些挂在 title 上。 */
const queuedHint = computed(
  () => "排队等待：" + visibleQueued.value.map((item) => item.label).join("、")
);

/* 画哪几根：
   - 普通任务：整批那根按 batchRow 判断，下载那根恒画；
   - 「检测更新」：只有整批一根（第几位主播），下载那根与速率都不画 ——
     一个文件都没下，画出来只有 0% 和 0 B/s，看着像卡住。整批只有一位时
     batchRow 是假的，这里补一句"只画整批"，否则整条会是空的。 */
const showBatch = computed(
  () => batchRow.value || (progressOnly.value && task.running)
);
const showStep = computed(() => !progressOnly.value);
</script>

<template>
  <div class="transport" :class="{ tall: taskbarTall }" data-test="taskbar">
    <!-- 边框流光：走带条是"这台机器正在干活"的唯一常驻证据，一圈慢慢跑的
         光比任何文案都先被眼睛接到。组件改自 Inspira UI 的 border-beam。 -->
    <BorderBeam :duration="6" :size="120" :border-width="1" />

    <div class="head">
      <span class="head-dot" />
      <span class="head-label clip" data-test="taskbar-head">{{ headLabel }}</span>
    </div>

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
        <span class="num t-aux" data-test="taskbar-batch-pct">{{ batchPercent }}%</span>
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
        <span class="num t-aux" data-test="taskbar-step-pct">{{ stepPercent }}%</span>
      </template>
    </div>

    <!-- 仪表：只有"正在跑"这件事需要数字，所以速率跟着下载那根一起出现 -->
    <div class="meters">
      <span v-if="showStep" class="meter">
        <i class="lbl">速率</i>
        <b class="num">{{ fmt.fmtSpeed(task.speed) }}</b>
      </span>
      <span class="meter">
        <i class="lbl">已用</i>
        <b class="num">{{ timecode }}</b>
      </span>

      <!-- 排队项：加入清单 / 检测更新 / 单个主播采集忙时会排进队列。
           没有这个角标，用户点完只会看到"没反应"，然后怀疑是不是没点上。 -->
      <span
        v-if="visibleQueued.length" class="queued" data-test="taskbar-queued"
        :title="queuedHint"
      >
        <AppIcon name="time" :size="12" />
        排队 {{ visibleQueued.length }}
      </span>

      <span class="meters-actions">
        <n-button quaternary size="tiny" @click="emit('detail')">详情</n-button>
        <n-button type="error" secondary size="tiny" @click="cancelTask">停止</n-button>
      </span>
    </div>
  </div>
</template>

<style scoped>
/* 走带条是机器的下沿：材质比面板高一档（浮起），顶部那道内高光就是它和
   内容区的分界，不再靠 1px 描边喊。 */
.transport {
  position: relative;
  flex: none;
  height: var(--transport-h);
  display: grid;
  grid-template-columns: minmax(140px, 22%) minmax(0, 1fr) auto;
  align-items: center;
  gap: var(--sp-lg);
  padding: 0 var(--sp-lg);
  background: var(--bg-elevated);
  border-top: 1px solid var(--line);
  box-shadow: inset 0 1px 0 var(--edge-top);
}
.transport.tall {
  height: var(--transport-h-tall);
}

.head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
}
/* 全窗口唯一的青色 live 点：辅助青只表"正在运行"，别处不许再用它做点缀 */
.head-dot {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--alt);
  box-shadow: 0 0 0 3px var(--alt-soft), 0 0 10px var(--glow-alt);
}
.head-label {
  font-size: var(--fs-body);
  font-weight: var(--fw-medium);
  color: var(--text-1);
}

/* 两根轨共用一份列宽（图标 / 轨 / 文字 / 百分比），上下才对得齐。 */
.bars {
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
  max-width: 240px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
}

.meters {
  display: flex;
  align-items: center;
  gap: var(--sp-lg);
}
.meter {
  display: inline-flex;
  align-items: baseline;
  gap: 6px;
  white-space: nowrap;
}
.meter b {
  font-size: var(--fs-body);
  font-weight: var(--fw-medium);
  color: var(--text-1);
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
.meters-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-xs);
}

/* 窄窗：仪表先让位（速率与已用是"看着安心"的信息，不是必须），
   走带头与两根轨留下——它们说的是"卡住了没有"。 */
@media (max-width: 1280px) {
  .transport {
    grid-template-columns: minmax(120px, 18%) minmax(0, 1fr) auto;
    gap: var(--sp-md);
  }
  .meter {
    display: none;
  }
}
</style>
