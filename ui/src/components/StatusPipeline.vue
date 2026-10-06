<script setup>
/**
 * 状态流水线：链接 → 内核 → 浏览器 → 落盘。
 *
 * 它挂在**标题栏**上（P8 从主页搬上来），因为这条线说的是"这台机器的通路通不通"，
 * 而不是"主页上有什么"。以前它是主页状态带的一部分，于是每切到别的页面就看不到
 * 了 —— 而"内核连上了没有"这件事在任何一页都成立，也任何一页都可能想知道。
 *
 * 四个节点恒在（它们描述通路，不是"当前有没有任务"）；跑起来时只有一个节点对
 * 亮着，另有一道束流骑在正在走的那一段上。
 *
 * **两个节点自带状态**（P8 把主页原来的三格状态折进来了）：
 *   内核 —— 在线 / 未连接；浏览器 —— 已接管 / 未接管。
 * 三格里的第三格「登录态」不在这儿：侧栏底部那枚账号位本来就是它的落点，
 * 同一个事实挂两处只会有一天改一处漏一处。详情（版本号、接管的含义）走原生
 * `title`，不挂 Naive 浮层 —— 标题栏是拖拽区，浮层在拖拽区里更容易出怪事。
 *
 * 常驻动画预算：运行前 0 个。束流只在 `task.running` 时 `v-if` 上来，
 * 并且只画当前那一段（三段同时亮就等于三条常驻动画，见 docs/DESIGN.md §5）。
 */
import { computed, ref } from "vue";
import AppIcon from "./AppIcon.vue";
import AnimatedBeam from "./inspira/AnimatedBeam.vue";
import { browser, session, task } from "../api";

const NODES = [
  { key: "link", label: "链接", icon: "link" },
  { key: "kernel", label: "内核", icon: "server" },
  { key: "browser", label: "浏览器", icon: "globe" },
  { key: "disk", label: "落盘", icon: "save" },
];

const version = computed(() => session.system.version || "");

/**
 * 节点上的状态。`plain` 是不承载状态的两个节点（链接、落盘）。
 *
 * 三档的语义与主页原来那三格保持一致：通=功能绿，不通才用会刺眼的颜色，
 * "本来就没发生"是中性（未接管是常态，不该报警）。
 */
const nodes = computed(() => ({
  kernel: {
    tone: session.connected ? "ok" : "err",
    state: session.connected ? "在线" : "未连接",
    title: session.connected
      ? `内核在线${version.value ? " · v" + version.value : ""}`
      : "内核未连接，任务发不出去",
  },
  browser: {
    tone: browser.attached ? "ok" : "idle",
    state: browser.attached ? "已接管" : "未接管",
    title: browser.attached ? "已接管，可以驱动页面采集" : "未接管，只在采集时才接管",
  },
}));

function nodeState(key) {
  return nodes.value[key] || { tone: "plain", state: "", title: "" };
}

const pipeRef = ref(null);
const nodeEls = ref([]);
function setNodeEl(index, el) {
  nodeEls.value[index] = el;
}

/** 束流当前骑在哪一段（0=链接→内核，1=内核→浏览器，2=浏览器→落盘）；-1 = 没在跑。 */
const leg = computed(() => {
  if (!task.running) return -1;
  const state = task.state;
  if (state === "downloading") return 2;
  if (["collecting", "waiting_login", "waiting_captcha"].includes(state)) return 1;
  return 0;
});

const beamFrom = computed(() => (leg.value >= 0 ? nodeEls.value[leg.value] : null));
const beamTo = computed(() => (leg.value >= 0 ? nodeEls.value[leg.value + 1] : null));

function nodeClass(index) {
  if (leg.value < 0) return "idle";
  if (index === leg.value || index === leg.value + 1) return "now";
  return index < leg.value ? "passed" : "next";
}
</script>

<template>
  <div
    ref="pipeRef"
    class="pipeline"
    data-test="pipeline"
    :data-leg="leg"
    :data-running="task.running ? 'true' : 'false'"
  >
    <AnimatedBeam
      v-if="leg >= 0 && beamFrom && beamTo"
      :key="leg"
      :container-ref="pipeRef"
      :from-ref="beamFrom"
      :to-ref="beamTo"
      :duration="2.6"
      :path-width="2"
      :path-opacity="0.5"
    />
    <template v-for="(node, index) in NODES" :key="node.key">
      <span v-if="index" class="link" :class="{ 'is-now': leg === index - 1 }" />
      <div
        :ref="(el) => setNodeEl(index, el)"
        class="node"
        :class="[nodeClass(index), `tone-${nodeState(node.key).tone}`]"
        :data-test="`pipe-node-${node.key}`"
        :data-state="nodeState(node.key).tone"
        :title="nodeState(node.key).title || node.label"
      >
        <span class="node-dot" />
        <AppIcon :name="node.icon" :size="13" />
        <span class="node-label">{{ node.label }}</span>
        <span v-if="nodeState(node.key).state" class="node-state">
          {{ nodeState(node.key).state }}
        </span>
      </div>
    </template>
  </div>
</template>

<style scoped>
/*
  容器必须 position: relative —— 束流是绝对铺满它的一层。
  横向铺开、节点之间用可伸缩的连接线撑开（不写死间距：标题栏宽度随窗口变）。
*/
.pipeline {
  position: relative;
  display: flex;
  align-items: center;
  min-width: 0;
  padding: 0 var(--sp-sm);
}
.node {
  display: flex;
  align-items: center;
  gap: 5px;
  flex: none;
  min-width: 0;
  color: var(--text-3);
  transition: color var(--mo-normal) var(--ease);
}
.node-label {
  font-family: var(--font-display);
  letter-spacing: var(--track-label);
  text-transform: uppercase;
  font-size: var(--fs-note);
  white-space: nowrap;
}
/* 状态词（在线 / 已接管）只在宽窗出现：它是"详情"，窄窗靠点的颜色说同一件事。
   两个词各 3 字，四个节点并排就是 24 个字，1080px 的窗口装不下。 */
.node-state {
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-2);
  white-space: nowrap;
}
.node-dot {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background: var(--fill-soft);
  transition: background var(--mo-normal) var(--ease), box-shadow var(--mo-normal) var(--ease);
}

/* 连接线：吃掉节点之间的剩余宽度。正在走的那一段连它一起亮。 */
.link {
  flex: 1 1 12px;
  min-width: 10px;
  max-width: 64px;
  height: 1px;
  margin: 0 4px;
  background: var(--line);
  transition: background var(--mo-normal) var(--ease);
}
.link.is-now {
  background: var(--alt-soft);
}

/* —— 通不通：内核、浏览器两个节点的点自己带状态 ——
   与主页原来那三格同一套口径：通=功能绿，不通=红，没发生=中性。 */
.tone-ok .node-dot {
  background: var(--ok);
}
.tone-err .node-dot {
  background: var(--err);
  box-shadow: 0 0 0 3px var(--err-soft);
}
.tone-idle .node-dot {
  background: var(--text-3);
}

/* —— 跑到哪了：辅助青只在"正在运行"出现（它恒表这一件事） —— */
.node.now {
  color: var(--text-1);
}
.node.now .node-dot {
  background: var(--alt);
  box-shadow: 0 0 0 3px var(--alt-soft);
}
.node.passed {
  color: var(--text-2);
}
.node.passed .node-dot {
  background: var(--line-strong);
}

/* 窄窗：先把状态词收掉，再收标签 —— 点是最后才收的，整条线的意思是"通不通"，
   而那个意思由点承担。
   1280 是量出来的：标题栏左边（品牌 + 状态胶囊 + 半句说明）约 450px、
   右边（两个图标钮 + 三个窗口钮）约 210px，四个节点带状态词要 440px 上下。 */
@media (max-width: 1280px) {
  .node-state {
    display: none;
  }
}
@media (max-width: 1000px) {
  .node-label {
    display: none;
  }
  .link {
    max-width: 36px;
  }
}
</style>
