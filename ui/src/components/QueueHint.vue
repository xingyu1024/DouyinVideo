<script setup>
/**
 * 事前排队预告 —— 「点这一下之前」就该看见的那句话。
 *
 * 排队反馈原先分了三层，其中只有「事前」这一层在两个页面各写各的：主页压根没有，
 * 清单页的加入弹窗用一条常驻灰字、行内按钮却把同一件事塞进 hover tooltip，
 * 于同一页里就有两套皮。这里把那一层收成**一个组件、一句文案**，三个宿主一律
 * 写成 `<QueueHint v-if="task.running" data-test="…" />`，只负责把它挂在该在的位置：
 *
 *   · 主页发射台：命令栏下方（粘完链接、按「开始下载」之前就能看见）；
 *   · 主页清单：筛选段与表格之间（覆盖「加入主播 / 检测更新 / 行内采集 / 行内检查」
 *     四个会排队的入口，不必给每个按钮各配一句）；
 *   · 加入主播弹窗：字段注脚（模态遮住了页面那条，弹窗里得自己有一条）。
 *
 * 组件**不读 store**：是否显示由宿主按 `task.running` 决定，三个调用点因此长得
 * 一模一样，也方便在桩态里单独挂载。文案与版式才是必须单源的那部分。
 *
 * 刻意**不碰**的两层：点击之后 `startTask()` 统一发的绿色「已排入队列」通知，
 * 以及 `TaskBar.vue` 的「排队 N」角标（含 D81 那个「当前跑 home 时不重复列 home」
 * 的特例）。那两层说的是「已经排上了」，这一层说的是「按下去会排上」，不是一件事。
 *
 * 版式不另起炉灶：文字直接用样式入口里的全局 `.field-hint`（fs-note / lh-note /
 * text-3），本组件只负责把图标和它排成一行。弹窗内容 teleport 到 body，全局类
 * 照样选得中；scoped 里再抄一份 `.field-hint` 既选不中也会被守卫判违规。
 */
import AppIcon from "./AppIcon.vue";

/** 全站唯一一份事前排队文案。要改就改这里，别回宿主里各改各的。 */
const QUEUE_HINT_TEXT = "已有任务在跑，这一趟会排进队列，当前任务结束后自动开始";
</script>

<template>
  <div class="queue-hint" role="status">
    <AppIcon name="time" :size="13" class="queue-icon" />
    <span class="field-hint">{{ QUEUE_HINT_TEXT }}</span>
  </div>
</template>

<style scoped>
/* 只管「图标 + 文字同一行」；字号与颜色全交给全局 .field-hint。
   role=status 让读屏软件在任务开始/结束时报一次，不抢焦点、不加动画。 */
.queue-hint {
  display: flex;
  align-items: center;
  gap: var(--sp-xs);
  min-width: 0;
}
.queue-icon {
  flex: none;
  color: var(--info);
}
</style>
