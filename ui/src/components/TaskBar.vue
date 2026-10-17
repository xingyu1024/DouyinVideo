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
 *
 * stopped 态（断点续传）：用户按停止后条子**不消失**，转成「已停止」——
 * 进度轨、仪表、排队角标、BorderBeam 全不画（常驻动画预算：非运行 0 个），
 * 走带头的 live 点换成中性点（辅助青只表"正在运行"），动作区换成
 * 「继续 / 知道了」两枚。判据是 task.stoppedRun（end 事件 status=cancelled
 * 时置上），不是本地自己记的"我刚点了停止"。
 */
import { computed } from "vue";
import { NButton, NProgress } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import BorderBeam from "./inspira/BorderBeam.vue";
import {
  batchRow, cancelTask, dismissStoppedRun, fmt, progressOnly, resumeTask, task,
  taskbarTall,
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

/**
 * stopped 态：这条任务是"被用户停止、可以继续"的。
 * 由 task.stoppedRun 说话（end 事件 status=cancelled 时内核置上的凭据），
 * 清空它的两条路：新任务 begin（续跑开跑了）与「知道了」（只清本地）。
 */
const stopped = computed(() => Boolean(task.stoppedRun));

/** stopped 态的走带头：「已停止：{任务名}」——任务名是这条还能认的东西。 */
const stoppedHead = computed(
  () => `已停止：${task.stoppedRun?.label || task.label || "任务"}`
);

function onResume() {
  // run_id 由内核在 end 事件里带上（status=cancelled 才有）；
  // 缺失时的准话由 store 出（不发一个缺 id 的请求出去）
  resumeTask(task.stoppedRun?.run_id);
}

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
         光比任何文案都先被眼睛接到。组件改自 Inspira UI 的 border-beam。
         stopped 态不画 —— 常驻动画预算：非运行 0 个。 -->
    <BorderBeam v-if="!stopped" :duration="6" :size="120" :border-width="1" />

    <div class="head">
      <span class="head-dot" :class="{ stopped }" />
      <span class="head-label clip" data-test="taskbar-head">
        {{ stopped ? stoppedHead : headLabel }}
      </span>
    </div>

    <!-- ===================== 运行态：做什么 → 走到哪 → 多快 ===================== -->
    <template v-if="!stopped">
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
    </template>

    <!-- ===================== stopped 态：已停止 → 继续 / 知道了 =====================
         进度轨、仪表、排队角标都不画：停了就没有"走到哪、多快"可报，画出来
         只会是一格定住的 0%。中间那句是 state 事件的 detail（内核原文），
         标题栏胶囊也显示同一句 —— 两处一个出处，不另造文案。
         网格仍按运行态三列占位：走带头 / 说明 / 动作，按钮留在右下角。 -->
    <template v-else>
      <span v-if="task.detail" class="stop-note t-aux t-mute clip">{{ task.detail }}</span>
      <div class="meters">
        <span class="meters-actions">
          <n-button
            type="primary" size="tiny" data-test="taskbar-resume" @click="onResume"
          >
            继续
          </n-button>
          <n-button
            quaternary size="tiny" data-test="taskbar-resume-dismiss"
            @click="dismissStoppedRun"
          >
            知道了
          </n-button>
        </span>
      </div>
    </template>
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
/* stopped 态：点退成中性灰，辉光也收掉 —— 那一圈光是"活着"的暗示，
   停了还亮着就是在演一个还在跑的任务（辅助青只表正在运行，见上） */
.head-dot.stopped {
  background: var(--text-3);
  box-shadow: 0 0 0 3px var(--fill-soft);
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

/* stopped 态中间那句：内核 state 事件的 detail（"进度已保留，可以继续"）。
   它回答"这条为什么不动了"，不是控件，所以只借 t-mute 的次级弱化色；
   超宽时截断（任务名再长也不许把两枚按钮挤出条子）。 */
.stop-note {
  min-width: 0;
  max-width: 420px;
  overflow: hidden;
  white-space: nowrap;
  text-overflow: ellipsis;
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
