<script setup>
/**
 * 实时日志。
 *
 * 三条容易被忽略的细节：
 *  1. **贴底跟随是可关的** —— 用户往上翻看历史时，新日志不能把他拽回底部；
 *  2. 只渲染末尾若干行，见 RENDER_LIMIT：默认级别是「全部」，2000 行全铺进 DOM
 *     会明显掉帧（而且这份组件在任务抽屉与内嵌浏览器面板里可能同时挂两份）；
 *  3. 级别色只用功能色，不参与品牌色的那套语义。
 */
import { computed, nextTick, ref, watch } from "vue";
import { NButton, NSelect, NSwitch, NTooltip } from "naive-ui";
import AppIcon from "./AppIcon.vue";
import { notify } from "../api";

/** 最多往 DOM 里放多少行。日志是贴底看的，更早的行用「复制」取全量即可。 */
const RENDER_LIMIT = 400;

const props = defineProps({
  lines: { type: Array, default: () => [] },
  height: { type: String, default: "320px" },
  // 宿主高度不定（比如内嵌浏览器下方那条）时用 fill：日志区自己撑满剩余空间，
  // 而不是吃一个写死的高度 —— 写死的话容器一矮就溢出。
  fill: { type: Boolean, default: false },
  clearable: { type: Boolean, default: false },
  title: { type: String, default: "运行日志" },
});
const emit = defineEmits(["clear"]);

const LEVELS = [
  { label: "全部级别", value: "all" },
  { label: "调试", value: "debug" },
  { label: "信息", value: "info" },
  { label: "警告", value: "warn" },
  { label: "错误", value: "error" },
];

const level = ref("all");
const follow = ref(true);
const box = ref(null);

function normalize(value) {
  const text = String(value || "info").toLowerCase();
  if (text.startsWith("warn")) return "warn";
  if (text.startsWith("err")) return "error";
  if (text.startsWith("debug")) return "debug";
  return "info";
}

const filtered = computed(() =>
  level.value === "all"
    ? props.lines
    : props.lines.filter((line) => normalize(line.level) === level.value)
);

/** 真正进 DOM 的那一段（末尾 RENDER_LIMIT 行）。 */
const shown = computed(() => {
  const rows = filtered.value;
  return rows.length > RENDER_LIMIT ? rows.slice(-RENDER_LIMIT) : rows;
});

/** 被挡在窗口外、没渲染的行数，用来在顶部说明一句。 */
const hiddenCount = computed(() => filtered.value.length - shown.value.length);

/** 有问题时给一眼可见的计数，省得在一堆 info 里翻。 */
const problems = computed(
  () => props.lines.filter((line) => normalize(line.level) !== "info").length
);

/**
 * 贴底跟随盯的是**末行本身**，不是行数。
 *
 * 窗口填满 RENDER_LIMIT 之后，每来一条新行就挤掉最老的一条，`shown.length`
 * 从此纹丝不动；照着长度 watch 的话，日志一过 400 行界面就再也不跟底了 ——
 * 而这段日志恰恰是跑长批次时最需要看着它动的那一段。行对象是 markRaw 的稳定
 * 引用，同一行重算不会触发，所以盯身份既不漏也不多发。
 */
const lastRow = computed(() => shown.value[shown.value.length - 1] || null);

watch(
  lastRow,
  async () => {
    if (!follow.value) return;
    await nextTick();
    if (box.value) box.value.scrollTop = box.value.scrollHeight;
  }
);

async function copyAll() {
  try {
    await navigator.clipboard.writeText(
      filtered.value.map((l) => `${l.ts} [${normalize(l.level)}] ${l.text}`).join("\n")
    );
    notify(true, "日志已复制", `共 ${filtered.value.length} 行`);
  } catch {
    notify(false, "复制失败", "系统拒绝了剪贴板访问");
  }
}
</script>

<template>
  <div class="flex min-h-0 flex-col gap-2" :class="fill ? 'h-full' : ''">
    <div class="flex flex-wrap items-center gap-2">
      <span class="t-h3 min-w-0 truncate">{{ title }}</span>
      <span v-if="problems" class="badge-err">{{ problems }} 条异常</span>
      <span class="flex-1" />
      <n-select
        v-model:value="level" size="small" style="width: 118px" :options="LEVELS"
        :consistent-menu-width="false"
      />
      <n-tooltip trigger="hover">
        <template #trigger>
          <div class="flex items-center gap-2 px-1">
            <n-switch v-model:value="follow" size="small" />
            <span class="t-aux t-mute whitespace-nowrap">贴底</span>
          </div>
        </template>
        开启后新日志会自动滚到最新；往上翻看历史时把它关掉
      </n-tooltip>
      <n-button quaternary size="small" @click="copyAll">
        <template #icon><AppIcon name="copy" :size="14" /></template>
        复制
      </n-button>
      <n-button v-if="clearable" quaternary size="small" @click="emit('clear')">
        <template #icon><AppIcon name="delete" :size="14" /></template>
        清空
      </n-button>
    </div>

    <div
      ref="box" class="log-box mat-well" :class="fill ? 'min-h-0 flex-1' : ''"
      :style="fill ? undefined : { height }"
      data-test="log-stream"
    >
      <div v-if="!filtered.length" class="grid h-full place-items-center t-aux t-dim">
        暂无日志
      </div>
      <div v-else-if="hiddenCount" class="log-more t-dim" data-test="log-more">
        更早的 {{ hiddenCount }} 行未展开（用「复制」可拿到全部 {{ filtered.length }} 行）
      </div>
      <div
        v-for="(line, index) in shown" :key="line.id ?? index"
        class="log-line" :class="`lv-${normalize(line.level)}`"
      >
        <span class="log-ts mono">{{ line.ts }}</span>
        <span class="log-lv">{{ normalize(line.level) }}</span>
        <span class="log-tx">{{ line.text }}</span>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 井身材质交给全局 .mat-well：底色、描边、内投影与设置页那些滚动区是同一块「井」，
   这里只管字号和裁剪。日志是等宽读秒的场合，mono 在这儿是内容而不是装饰。 */
.log-box {
  overflow: auto;
  padding: var(--sp-sm) 0;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  line-height: 1.55;
}
.log-line {
  display: flex;
  gap: var(--sp-sm);
  padding: 0 var(--sp-md);
  white-space: pre-wrap;
  word-break: break-all;
}
.log-more {
  padding: 0 var(--sp-md) var(--sp-sm);
  font-size: var(--fs-note);
  font-family: var(--font-family);
}
.log-line:hover {
  background: var(--bg-hover);
}
.log-ts {
  color: var(--text-3);
  flex: none;
}
.log-lv {
  flex: none;
  width: 46px;
  text-transform: uppercase;
  color: var(--text-3);
}
.log-tx {
  color: var(--text-2);
}
.lv-info .log-tx {
  color: var(--text-1);
}
.lv-warn .log-tx,
.lv-warn .log-lv {
  color: var(--warn);
}
.lv-error .log-tx,
.lv-error .log-lv {
  color: var(--err);
}
.lv-debug .log-tx {
  color: var(--text-3);
}

/* 异常计数：一体积色软底，不再描一圈红边 —— 井已经是暗的，
   再加一圈线只会让它看起来像个没点动的按钮。 */
.badge-err {
  padding: 0 var(--sp-sm);
  border-radius: var(--r-sm);
  background: var(--err-soft);
  color: var(--err);
  font-size: var(--fs-note);
  line-height: 18px;
}
</style>
