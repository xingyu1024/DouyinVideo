<script setup>
/**
 * 任务流水。改自 Inspira UI（MIT）的 `timeline`：一条竖脊上串着节点，节点旁边放正文。
 *
 * 与原件的四处不同（原件是营销页的画法，这里是仪表）：
 *   1. **没有滚动填充那道光**。原件用 `useScroll` + `useTransform` 让一条紫→蓝的
 *      渐变跟着滚动往下长（方案 §5.2 定了不新增色相，`tests/test_ui_style.py` 的
 *      禁用名单也不放紫色进来）；而且任务历史一屏就放得下，滚动进度恒等于 0，
 *      那条"正在填充"的光永远停在起点 —— 它是一个不表任何东西的装饰。
 *   2. **正文走一个具名插槽，不按 `item.id` 开动态插槽**。原件要宿主为每个 id
 *      写一段 `<template #901>`，任务一多（第 4 条与第 40 条）模板就得跟着长。
 *      现在循环在组件里，正文由调用方写一次。
 *   3. **整行是一个按钮，不是"点 + 正文"两个热点**。这一页的节点就是"选中这次任务"
 *      这个动作本身，正文里不再放交互件 —— 于是行可以是原生 `button`，
 *      Tab 一次停一站，回车与点击走同一条路。（副作用：行内放不下删除钮，
 *      删除与"看这批作品"搬到右侧详情列，一次只操作选中的那条。）
 *   4. **密度与配色全部换成令牌**，并去掉 `max-w-7xl` 那套营销页外距：
 *      行高跟着 `--row-h` 走，窗口矮的时候它得肯塌。
 *
 * 用法：`items` 形如 `[{ id, tone, label }]`，`tone` 是语义档（ok/err/warn/live/idle），
 * 只决定节点那颗点的颜色；正文放 `#node`，作用域里给回 `item` 与 `active`。
 */
const props = defineProps({
  items: { type: Array, default: () => [] },
  selected: { type: [Number, String], default: null },
});
const emit = defineEmits(["select"]);
</script>

<template>
  <div class="timeline" data-test="timeline">
    <span class="tl-rail" aria-hidden="true" />
    <button
      v-for="item in props.items"
      :key="item.id"
      type="button"
      class="tl-row"
      :class="{ active: item.id === props.selected }"
      :data-tone="item.tone || 'idle'"
      :data-test="`tl-${item.id}`"
      :aria-pressed="item.id === props.selected"
      @click="emit('select', item.id)"
    >
      <span class="tl-dot" aria-hidden="true" />
      <span class="tl-body">
        <slot name="node" :item="item" :active="item.id === props.selected" />
      </span>
    </button>
  </div>
</template>

<style scoped>
.timeline {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
}
/* 竖脊：一道发丝线，从第一个节点的心口走到最后一个节点的心口。
   左右都落在点那一列的正中（22px 列宽 - 1px 线宽的一半）。 */
.tl-rail {
  position: absolute;
  top: calc(var(--row-h) / 2);
  bottom: calc(var(--row-h) / 2);
  left: 10px;
  width: 1px;
  background: var(--line);
  pointer-events: none;
}
.tl-row {
  display: grid;
  grid-template-columns: 22px minmax(0, 1fr);
  align-items: start;
  min-height: var(--row-h);
  padding: 0;
  border: none;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font-family: var(--font-family);
}
.tl-dot {
  width: 9px;
  height: 9px;
  margin-top: calc((var(--row-h) - 9px) / 2);
  justify-self: center;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-pill);
  background: var(--bg-surface);
  transition: box-shadow var(--mo-fast) var(--ease),
              background var(--mo-fast) var(--ease);
}
.tl-row:hover .tl-dot {
  border-color: var(--text-3);
}
.tl-row:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 2px;
  border-radius: var(--r-sm);
}
/* 选中：点外圈一道品牌红的环。正文那层的选中态由宿主自己画（它才知道自己多高）。 */
.tl-row.active .tl-dot {
  box-shadow: 0 0 0 3px var(--brand-soft);
  border-color: var(--brand);
}

/* 语义档只改点的填充色：成功绿 / 失败红 / 部分成功黄 / 运行中青 / 其余灰。
   这里没有循环动画 —— 常驻动画的预算是"运行前 0 个"（方案 §6.3），
   "正在跑"这件事由点是青色来说，不需要它再呼吸一次。 */
.tl-row[data-tone="ok"] .tl-dot { background: var(--ok); border-color: var(--ok); }
.tl-row[data-tone="err"] .tl-dot { background: var(--err); border-color: var(--err); }
.tl-row[data-tone="warn"] .tl-dot { background: var(--warn); border-color: var(--warn); }
.tl-row[data-tone="live"] .tl-dot { background: var(--alt); border-color: var(--alt); }
.tl-row[data-tone="idle"] .tl-dot { background: var(--fill-soft); }
</style>
