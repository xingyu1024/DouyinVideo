<script setup>
/**
 * 悬停信息卡。改自 Inspira UI（MIT）的 `animated-tooltip`：指针停在某块表面上时，
 * 上方浮出一张跟着指针轻微偏转的小卡，用来放那块表面上写不下的字。
 *
 * 与原件的四处不同：
 *   1. **它是壳，不是头像堆**。原件自己 `v-for` 渲染一串 `-mr-4` 相互叠住的
 *      圆头像（那是"团队页"的画法），卡片贴在其中一个上面。本项目的用法是
 *      封面横带：一块矩形缩略图配一行写不下的标题。所以被悬停的东西交回默认
 *      插槽，组件只管那张浮卡。
 *   2. **居中不吃 transform**。原件用 `left-1/2 -translate-x-1/2` 居中，又把
 *      `translateX / rotate` 交给 Motion 写进同一个 transform —— 两边只能活
 *      一个。这里居中走 `left:0; right:0; width:max-content; margin-inline:auto`，
 *      把 transform 整条留给偏转与倾斜。横带也因此不必做成滚动容器（滚起来
 *      会把绝对定位的卡裁掉），窄窗时它自己换行。
 *   3. **颜色走令牌，并且去掉那两条彩边**。原件卡底是 emerald 与 sky 两道
 *      渐变 hairline（`via-emerald-500` / `via-sky-500`），方案 §3.2 定了
 *      主色全局唯一、功能色只表语义 —— 装饰用的第三种色相不能进来。改成一道
 *      `--line-strong` 实线；`bg-black` / `text-white` 换成 `--bg-elevated` /
 *      `--text-1`，浅色主题下才不是一块黑斑。
 *   4. **偏转收住，淡出去掉**。原件按指针位置转到 50°，那是给圆头像的夸张
 *      手感，一张写着文件名的卡转到 50° 就读不了了，这里最多 6°。原件还写了
 *      `:exit` 却没有 `AnimatePresence` 包着，那条是死代码；浮卡跟着指针走，
 *      淡出只会拖半拍，这里让它随 hover 直接消失。减动效时卡照样出现（它是
 *      这一格唯一写得出完整标题的地方），只是不弹。
 *
 * 用法：宿主给 `position: relative`（本组件已带），卡浮在宿主上方 8px。
 */
import { Motion } from "motion-v";
import { computed, ref } from "vue";
import { reducedMotion } from "../../theme/motion";

defineProps({
  /** 主行：一般是作品标题。 */
  label: { type: String, default: "" },
  /** 副行：作者、体积、时间这类次级信息。 */
  caption: { type: String, default: "" },
});

const hostRef = ref(null);
const shown = ref(false);
/** 指针相对宿主中心的偏移（px），用来做那一点偏转。 */
const offset = ref(0);

/* 减动效的两路来源（系统 prefers-reduced-motion + 设置里的「减动效」）合成在
   theme/motion.js 的一枚 ref 上。必须是响应式而不是 setup 里读一次：读一次的话，
   用户当场在设置页切到「减动效」时，已经挂着的浮卡还会继续弹。 */

function place(event) {
  const host = hostRef.value;
  if (!host) return;
  const box = host.getBoundingClientRect();
  offset.value = event.clientX - (box.left + box.width / 2);
}

function enter(event) {
  place(event);
  shown.value = true;
}

const motionProps = computed(() =>
  reducedMotion.value.value
    ? { initial: { opacity: 1 }, animate: { opacity: 1 }, transition: { duration: 0 } }
    : {
        initial: { opacity: 0, y: 12, scale: 0.94 },
        animate: { opacity: 1, y: 0, scale: 1 },
        transition: { type: "spring", stiffness: 320, damping: 24 },
      }
);

const lean = computed(() => ({
  translateX: `${(offset.value / 100) * 18}px`,
  rotate: `${(offset.value / 100) * 6}deg`,
}));
</script>

<template>
  <div
    ref="hostRef"
    class="tooltip-host"
    @mouseenter="enter"
    @mousemove="place"
    @mouseleave="shown = false"
  >
    <slot />
    <Motion
      v-if="shown && (label || caption)"
      class="tooltip-card"
      :style="lean"
      v-bind="motionProps"
      aria-hidden="true"
    >
      <span class="tooltip-label clip">{{ label }}</span>
      <span v-if="caption" class="tooltip-caption clip">{{ caption }}</span>
    </Motion>
  </div>
</template>

<style scoped>
.tooltip-host {
  position: relative;
}
/* 悬停时把宿主提到相邻缩略图之上，卡才压得住旁边那一格 */
.tooltip-host:hover {
  z-index: 30;
}
.tooltip-card {
  position: absolute;
  bottom: calc(100% + 8px);
  /* 居中不吃 transform：见文件头第 2 条 */
  left: 0;
  right: 0;
  width: max-content;
  max-width: 260px;
  margin-inline: auto;
  transform-origin: 50% 100%;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px 10px;
  border: 1px solid var(--line);
  border-bottom-color: var(--line-strong);
  border-radius: var(--r-md);
  background: var(--bg-elevated);
  box-shadow: var(--sh-heavy), inset 0 1px 0 var(--edge-top);
  pointer-events: none;
  white-space: nowrap;
}
.tooltip-label {
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-1);
}
.tooltip-caption {
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
}
</style>
