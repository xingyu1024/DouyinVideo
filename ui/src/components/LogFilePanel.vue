<script setup>
/**
 * 设置页「运行日志」面板（原型同款）：左边日志文件列表，右边正文。
 *
 * 和 LogStream 的分工：LogStream 是任务进行中的实时流（带级别筛选、贴底开关、
 * 清空），这里看的是已经落盘的日志文件 —— 文件切换 + 自动跟随 + 复制就够，
 * 不把实时流那套工具栏塞进来。
 */
import { computed, nextTick, onMounted, ref, watch } from "vue";
import AppIcon from "./AppIcon.vue";
import { fmt, notify } from "../api";
import { copyText } from "../utils/desktop";

const props = defineProps({
  files: { type: Array, default: () => [] },
  current: { type: String, default: "" },
  lines: { type: Array, default: () => [] },
  /** 宿主给了确定高度（如诊断页下半区）时撑满它，否则用日志页的定高 286px。 */
  fill: { type: Boolean, default: false },
});
const emit = defineEmits(["select"]);

const box = ref(null);
/** 往上翻看历史时暂停跟随，滚回底部自动恢复（与 LogStream 同一套判据）。 */
const follow = ref(true);

function normalize(value) {
  const text = String(value || "info").toLowerCase();
  if (text.startsWith("warn")) return "warn";
  if (text.startsWith("err")) return "error";
  if (text.startsWith("debug")) return "debug";
  return "info";
}

const rows = computed(() =>
  props.lines.map((line) => {
    const level = normalize(line.level);
    return {
      line,
      level,
      label: level === "error" ? "ERROR" : level.toUpperCase(),
    };
  })
);

function scrollToBottom() {
  const el = box.value;
  if (!el) return;
  el.scrollTop = el.scrollHeight;
}

function onScroll() {
  const el = box.value;
  if (!el) return;
  follow.value = el.scrollHeight - el.scrollTop - el.clientHeight <= 8;
}

// 组件挂载时日志可能已经载入（在别的分区点进来），直接停在最新一行。
onMounted(async () => {
  await nextTick();
  scrollToBottom();
});

// 切文件是一次新的阅读：从最新一行开始，不受上一份文件滚到哪的影响。
watch(
  () => props.current,
  async () => {
    follow.value = true;
    await nextTick();
    scrollToBottom();
  }
);

watch(
  () => props.lines,
  async () => {
    if (!follow.value) return;
    await nextTick();
    scrollToBottom();
  }
);

async function copyAll() {
  const text = props.lines
    .map((line) => `${line.ts || ""} [${normalize(line.level).toUpperCase()}] ${line.text}`.trim())
    .join("\n");
  const ok = await copyText(text);
  if (ok) notify(true, "日志已复制", `共 ${props.lines.length} 行`);
  else notify(false, "复制失败", "系统拒绝了剪贴板访问");
}
</script>

<template>
  <div class="logpanel" :class="{ 'is-fill': fill }" data-test="settings-log-panel">
    <aside class="log-side">
      <div class="log-side-head">
        <span>日志文件</span>
        <span class="log-count">{{ files.length }} 份</span>
      </div>
      <div class="log-files">
        <button
          v-for="file in files" :key="file.name"
          type="button" class="log-file" :class="{ active: current === file.name }"
          :aria-pressed="current === file.name"
          :data-test="`settings-log-file-${file.name}`"
          @click="emit('select', file.name)"
        >
          <span class="mono clip">{{ file.name }}</span>
          <span class="log-size num">{{ fmt.fmtBytes(file.size) }}</span>
        </button>
        <div v-if="!files.length" class="log-empty-side">还没有日志文件</div>
      </div>
    </aside>

    <div class="log-main">
      <div class="log-head">
        <span class="log-title">
          <i class="ld" aria-hidden="true" />
          <span class="mono clip">{{ current || "未载入日志" }}</span>
        </span>
        <span class="log-tools">
          <span
            class="log-follow" :class="{ paused: !follow }"
            :title="follow ? '新内容自动滚到最新' : '已暂停跟随，滚回底部自动恢复'"
          >
            自动跟随
          </span>
          <button
            type="button" class="minibtn" data-test="settings-log-copy"
            @click="copyAll"
          >
            <AppIcon name="copy" :size="12" />复制
          </button>
        </span>
      </div>
      <div
        ref="box" class="log-lines" role="log" aria-label="运行日志"
        data-test="settings-log-lines" @scroll.passive="onScroll"
      >
        <div v-if="!rows.length" class="log-empty">暂无日志</div>
        <div
          v-for="row in rows" :key="row.line.id ?? row.line.ts + row.line.text"
          class="ll" :class="`lv-${row.level}`"
        >
          <span class="lt">{{ row.line.ts }}</span>
          <span class="lv">{{ row.label }}</span>
          <span class="lm">{{ row.line.text }}</span>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 面板定高：文件列表与正文各自在框内滚，谁都不许把整块撑高或带着对方滚。 */
.logpanel {
  display: grid;
  grid-template-columns: 196px minmax(0, 1fr);
  height: 286px;
  min-width: 0;
  min-height: 0;
  background: var(--bg-well);
}
.logpanel.is-fill {
  flex: 1;
  height: auto;
  min-height: 0;
}
.logpanel.is-fill .log-lines {
  max-height: none;
}
.log-side {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-right: 1px solid var(--line);
  background: var(--bg-hover);
}
.log-side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  padding: 10px 13px;
  border-bottom: 1px solid var(--line);
  color: var(--text-2);
  font-size: var(--fs-aux);
  font-weight: var(--fw-semibold);
}
.log-count {
  color: var(--text-3);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  font-weight: var(--fw-regular);
}
.log-files {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  /* 滚到尽头不把滚轮传给外层 .panel-body，否则右侧正文会跟着整块上移。 */
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 6px;
}
.log-file {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  width: 100%;
  min-height: 34px;
  padding: 0 9px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  text-align: left;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.log-file:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.log-file.active {
  background: var(--bg-elevated);
  color: var(--text-1);
  font-weight: var(--fw-semibold);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--sh-light);
}
.log-file:focus-visible,
.minibtn:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: 1px;
}
.log-file .mono {
  min-width: 0;
  font-size: var(--fs-note);
}
.log-size {
  flex: none;
  color: var(--text-3);
  font-size: var(--fs-note);
}
.log-file.active .log-size {
  color: var(--text-2);
}
.log-main {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--bg-well);
}
.log-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  height: 38px;
  padding: 0 13px;
  border-bottom: 1px solid var(--line);
  color: var(--text-2);
  font-size: var(--fs-note);
}
.log-title {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  min-width: 0;
  font-size: var(--fs-note);
}
.ld {
  flex: none;
  width: 7px;
  height: 7px;
  border-radius: var(--r-pill);
  background: var(--ok);
  box-shadow: 0 0 8px var(--ok-soft);
}
.log-tools {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  flex: none;
  color: var(--text-3);
  font-size: var(--fs-note);
}
.log-follow {
  transition: opacity var(--mo-fast) var(--ease);
}
.log-follow.paused {
  opacity: 0.55;
}
.minibtn {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 25px;
  padding: 0 8px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-note);
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease),
    border-color var(--mo-fast) var(--ease);
}
.minibtn:hover {
  background: var(--bg-hover);
  border-color: var(--line-strong);
  color: var(--text-1);
}
.log-lines {
  flex: 1;
  min-height: 0;
  max-height: 238px;
  overflow: auto;
  overscroll-behavior: contain;
  padding: 10px 13px 12px;
  font-family: var(--font-mono);
  font-size: var(--fs-note);
  line-height: 1.85;
  color: var(--text-2);
}
.ll {
  display: grid;
  grid-template-columns: 64px 48px minmax(0, 1fr);
  column-gap: 10px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.lt {
  color: var(--text-3);
  font-variant-numeric: tabular-nums;
}
.lv {
  font-weight: var(--fw-semibold);
  color: var(--alt);
}
.lv-warn .lv {
  color: var(--warn);
}
.lv-error .lv {
  color: var(--err);
}
.lv-debug .lv {
  color: var(--text-3);
}
.lm {
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-note);
  letter-spacing: 0.01em;
}
.log-empty,
.log-empty-side {
  color: var(--text-3);
  font-family: var(--font-family);
  font-size: var(--fs-note);
}
.log-empty {
  display: grid;
  place-items: center;
  min-height: 160px;
}
.log-empty-side {
  padding: 10px 9px;
}

@media (max-width: 720px) {
  .logpanel {
    grid-template-columns: minmax(0, 1fr);
    height: auto;
    min-height: 0;
  }
  .log-side {
    border-right: none;
    border-bottom: 1px solid var(--line);
  }
  .log-files {
    flex-direction: row;
    overflow-x: auto;
    overflow-y: hidden;
  }
  .log-file {
    flex: none;
    width: auto;
    min-width: 156px;
  }
  .log-lines {
    max-height: 220px;
  }
  .ll {
    grid-template-columns: 58px 42px minmax(0, 1fr);
    column-gap: 6px;
  }
}
</style>
