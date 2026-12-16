<script setup>
/**
 * 命令带输入框的外壳。改自 Inspira UI（MIT）的 `input`（GlowingInput）：
 * 一层跟着指针走的径向渐变垫在控件底下，只在四周那 2px 缝里露出来，
 * 于是"聚焦了才亮的一圈边"就是"这里是主输入口"。
 *
 * 与原件的四处不同：
 *   1. **它不是 input，是插槽壳**。原件自己渲染 `<input>` 并接管 v-model，
 *      但本项目命令带里躺的是 `n-input`（IME、清空按钮、无障碍都归 Naive 的
 *      themeOverrides，见 docs/界面.md §3）。再抄一个原生 input 等于把那条
 *      口径拆成两套。所以本组件只提供"追光的边"，控件由默认插槽给。
 *   2. **颜色走令牌**。原件默认 `var(--blue-500)` 那枚蓝，不在本项目的色板里；
 *      默认换成 `var(--brand)`，底与边分别取 `--input-bg` / `--line`。
 *   3. **亮起来这件事改成可动画**。原件把渐变半径在 0px / 100px 之间切换，
 *      但渐变量本身不可插值，那句 `transition: duration-300` 是空的。
 *      这里渐变恒在，靠一层 opacity 淡入淡出，`transition` 才真的看得见。
 *   4. 触发口径按方案 §6.2：**focus-within**，不是 hover。输入口不需要
 *      "路过就亮"，它要说的是"键盘现在在这儿"。
 *
 * 用法：宿主给宽度，默认插槽里放输入控件。
 */
import { computed, onBeforeUnmount, ref } from "vue";

const props = defineProps({
  glowColor: { type: String, default: "var(--brand)" },
  /** 光斑半径（px）。 */
  radius: { type: Number, default: 120 },
  /** 露出的边宽（px），也就是内层与外壳的间距。 */
  rim: { type: Number, default: 2 },
});

const hostRef = ref(null);
const point = ref({ x: 0, y: 0 });
/** 追光只在焦点进来后可见：没聚焦时 pointermove 直接跳过，聚焦时按帧合并坐标，
 *  不在每个鼠标事件里读一次 getBoundingClientRect + 重算渐变。 */
let box = null;
let raf = 0;
let px = 0;
let py = 0;

const cssVars = computed(() => ({
  "--gi-glow": props.glowColor,
  "--gi-radius": `${props.radius}px`,
  "--gi-rim": `${props.rim}px`,
}));

const glowStyle = computed(() => ({
  background: `radial-gradient(${props.radius}px circle at ${point.value.x}px ${point.value.y}px, var(--gi-glow), transparent 80%)`,
}));

function onMove(event) {
  const host = hostRef.value;
  if (!host || !host.matches(":focus-within")) return;
  if (!box) box = host.getBoundingClientRect();
  px = event.clientX - box.left;
  py = event.clientY - box.top;
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = 0;
    point.value = { x: px, y: py };
  });
}

function onLeave() {
  box = null;
  if (raf) {
    cancelAnimationFrame(raf);
    raf = 0;
  }
}

function onFocusIn() {
  box = null;
}

onBeforeUnmount(() => {
  if (raf) cancelAnimationFrame(raf);
  raf = 0;
});
</script>

<template>
  <div
    ref="hostRef" class="glowing-input" :style="cssVars"
    @mousemove="onMove" @mouseleave="onLeave" @focusin="onFocusIn"
  >
    <div class="glowing-rim" :style="glowStyle" aria-hidden="true" />
    <div class="glowing-inner">
      <slot />
    </div>
  </div>
</template>

<style scoped>
.glowing-input {
  position: relative;
  isolation: isolate;
}
.glowing-rim {
  position: absolute;
  inset: 0;
  z-index: -1;
  border-radius: calc(var(--r-lg) + var(--gi-rim));
  opacity: 0;
  transition: opacity var(--mo-normal) var(--ease);
}
.glowing-inner {
  position: relative;
  background: var(--input-bg);
  border-radius: var(--r-lg);
  padding: var(--gi-rim);
}
/* 焦点进了这一层（不管是插槽里的 input 还是别的控件）才亮 */
.glowing-input:focus-within .glowing-rim {
  opacity: 0.9;
}
</style>
