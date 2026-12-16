<script setup>
/**
 * 全局命令面板（Ctrl+K）：页面跳转、设置分区直达、主题/密度/动效切换、
 * 检查更新、打开内嵌浏览器、打开任务详情。
 *
 * 纯本地过滤，无额外依赖；懒加载，首次 Ctrl+K 才拉取本 chunk。
 */
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRouter } from "vue-router";
import AppIcon from "./AppIcon.vue";
import { NAV_ITEMS } from "../router";
import {
  canCheck,
  data,
  motionPref,
  openBrowser,
  popOverlay,
  pushOverlay,
  runUpdateCheck,
  session,
  setDensity,
  setMotion,
  setTheme,
} from "../api";

const props = defineProps({
  show: { type: Boolean, default: false },
});
const emit = defineEmits(["update:show", "detail"]);

const router = useRouter();
const query = ref("");
const selected = ref(0);
const inputRef = ref(null);
const listRef = ref(null);

const PAGE_META = {
  home: { icon: "home", hint: "发射台 · 粘贴链接 / 拖入链接" },
  media: { icon: "gallery", hint: "浏览已下载的图片与视频" },
  authors: { icon: "list", hint: "管理跟随的主页" },
  records: { icon: "history", hint: "任务历史与作品记录" },
  settings: { icon: "settings", hint: "下载内容、路径、外观与诊断" },
};

const commands = computed(() => {
  const list = NAV_ITEMS.map((item, index) => ({
    id: `nav:${item.key}`,
    group: "页面",
    title: item.label,
    hint: PAGE_META[item.key]?.hint || "",
    icon: PAGE_META[item.key]?.icon || "home",
    keys: `Ctrl+${index + 1}`,
    keywords: `${item.key} ${item.label} page navigate 页面 跳转`,
    run: () => router.push(item.path),
  }));

  data.settings.groups.forEach((group, index) => {
    list.push({
      id: `settings:group-${index}`,
      group: "设置",
      title: `设置 · ${group.name}`,
      hint: `${group.items.length} 项设置`,
      icon: "settings",
      keywords: `settings ${group.name} 设置 ${group.items.map((item) => item.label).join(" ")}`,
      run: () => router.push(`/settings?section=group-${index}`),
    });
  });
  const fixedSections = [
    { key: "naming", title: "文件名模板", icon: "docs", hint: "下载文件的名字怎么拼" },
    { key: "appearance", title: "外观", icon: "theme", hint: "主题、密度与动效" },
    { key: "diagnostics", title: "数据与诊断", icon: "bug", hint: "版本、路径、备份与日志" },
  ];
  for (const section of fixedSections) {
    list.push({
      id: `settings:${section.key}`,
      group: "设置",
      title: `设置 · ${section.title}`,
      hint: section.hint,
      icon: section.icon,
      keywords: `settings ${section.title} 设置`,
      run: () => router.push(`/settings?section=${section.key}`),
    });
  }

  list.push(
    {
      id: "action:theme",
      group: "外观与操作",
      title: session.theme === "dark" ? "切换到浅色主题" : "切换到深色主题",
      hint: `当前：${session.theme === "dark" ? "深色" : "浅色"}`,
      icon: session.theme === "dark" ? "sun" : "moon",
      keywords: "theme dark light 主题 深色 浅色 外观",
      run: () => setTheme(session.theme === "dark" ? "light" : "dark"),
    },
    {
      id: "action:density",
      group: "外观与操作",
      title: session.density === "compact" ? "切换到舒适密度" : "切换到紧凑密度",
      hint: `当前：${session.density === "compact" ? "紧凑" : "舒适"}`,
      icon: "list",
      keywords: "density compact comfortable 密度 紧凑 舒适 外观",
      run: () => setDensity(session.density === "compact" ? "comfortable" : "compact"),
    },
    {
      id: "action:motion",
      group: "外观与操作",
      title: motionPref.value === "reduce" ? "开启动效" : "减弱动效",
      hint: `当前：${motionPref.value === "reduce" ? "减弱" : "完整"}`,
      icon: "play",
      keywords: "motion animation reduce 动效 动画 减弱 外观",
      run: () => setMotion(motionPref.value === "reduce" ? "full" : "reduce"),
    },
    {
      id: "action:browser",
      group: "外观与操作",
      title: "打开内嵌浏览器",
      hint: "登录 / 查看页面",
      icon: "globe",
      keywords: "browser login 浏览器 登录",
      run: () => openBrowser("manual"),
    },
    {
      id: "action:update",
      group: "外观与操作",
      title: "检查更新",
      hint: canCheck.value ? "立即检查新版本" : "正在检查 / 更新中",
      icon: "refresh",
      keywords: "update upgrade 更新 升级",
      disabled: !canCheck.value,
      run: () => runUpdateCheck(),
    },
    {
      id: "action:detail",
      group: "外观与操作",
      title: "打开任务详情与实时日志",
      hint: "查看进度与日志",
      icon: "terminal",
      keywords: "detail log task 任务 详情 日志",
      run: () => emit("detail"),
    },
  );
  return list;
});

const filtered = computed(() => {
  const tokens = query.value.trim().toLowerCase().split(/\s+/).filter(Boolean);
  if (!tokens.length) return commands.value;
  const scored = [];
  commands.value.forEach((cmd, order) => {
    const title = cmd.title.toLowerCase();
    const group = cmd.group.toLowerCase();
    const hint = (cmd.hint || "").toLowerCase();
    const keywords = (cmd.keywords || "").toLowerCase();
    let score = 0;
    for (const token of tokens) {
      // 标题命中权重远高于说明/关键词：搜「设置 外观」时，
      // 「设置 · 外观」必须排在只有说明里带“外观”的「设置」页面之前。
      if (title.includes(token)) score += 10;
      else if (keywords.includes(token)) score += 4;
      else if (group.includes(token)) score += 2;
      else if (hint.includes(token)) score += 1;
      else return;
    }
    const phrase = tokens.join(" ");
    if (title === phrase) score += 20;
    if (title.startsWith(tokens[0])) score += 6;
    scored.push({ cmd, score, order });
  });
  scored.sort((a, b) => b.score - a.score || a.order - b.order);
  return scored.map((entry) => entry.cmd);
});

const rows = computed(() => filtered.value.map((cmd, index) => ({
  ...cmd,
  index,
  showGroup: index === 0 || filtered.value[index - 1].group !== cmd.group,
})));

watch(query, () => { selected.value = 0; });
watch(filtered, () => {
  if (selected.value >= filtered.value.length) {
    selected.value = Math.max(0, filtered.value.length - 1);
  }
});

function close() {
  emit("update:show", false);
}

function execute(cmd) {
  if (!cmd || cmd.disabled) return;
  close();
  cmd.run();
}

function move(delta) {
  const total = filtered.value.length;
  if (!total) return;
  selected.value = (selected.value + delta + total) % total;
  nextTick(() => {
    listRef.value?.querySelector(`[data-index="${selected.value}"]`)
      ?.scrollIntoView({ block: "nearest" });
  });
}

function onEnter() {
  execute(filtered.value[selected.value]);
}

function onKeydown(event) {
  if (!props.show) return;
  if (event.key === "Escape") {
    event.preventDefault();
    close();
  } else if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    close();
  }
}

watch(
  () => props.show,
  (open, prev) => {
    if (open) {
      query.value = "";
      selected.value = 0;
      pushOverlay();
      window.addEventListener("keydown", onKeydown);
      nextTick(() => inputRef.value?.focus());
    } else if (prev) {
      popOverlay();
      window.removeEventListener("keydown", onKeydown);
    }
  },
  { immediate: true }
);

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeydown);
  if (props.show) popOverlay();
});
</script>

<template>
  <Teleport to="body">
    <div v-if="show" class="palette-backdrop" @mousedown.self="close">
      <div class="palette" role="dialog" aria-modal="true" aria-label="命令面板">
        <div class="palette-search">
          <AppIcon name="search" :size="16" />
          <input
            ref="inputRef" v-model="query" class="palette-input" type="text"
            placeholder="搜索页面、设置或操作…" aria-label="搜索命令" spellcheck="false"
            autocomplete="off" @keydown.down.prevent="move(1)"
            @keydown.up.prevent="move(-1)" @keydown.enter.prevent="onEnter"
            @keydown.esc.stop="close" @keydown.tab.prevent
          >
          <kbd class="palette-kbd">Esc</kbd>
        </div>

        <div ref="listRef" class="palette-list" role="listbox" aria-label="命令列表">
          <template v-if="rows.length">
            <template v-for="row in rows" :key="row.id">
              <div v-if="row.showGroup" class="palette-group">{{ row.group }}</div>
              <div
                class="palette-item" role="option"
                :class="{ active: row.index === selected, disabled: row.disabled }"
                :aria-selected="row.index === selected" :data-index="row.index"
                @mousedown.prevent @click="execute(row)" @mousemove="selected = row.index"
              >
                <span class="palette-ico"><AppIcon :name="row.icon" :size="15" /></span>
                <span class="palette-text">
                  <span class="palette-title">{{ row.title }}</span>
                  <span v-if="row.hint" class="palette-hint">{{ row.hint }}</span>
                </span>
                <kbd v-if="row.keys" class="palette-kbd">{{ row.keys }}</kbd>
              </div>
            </template>
          </template>
          <div v-else class="palette-empty">没有匹配的命令</div>
        </div>

        <div class="palette-foot">
          <span><kbd class="palette-kbd">↑</kbd><kbd class="palette-kbd">↓</kbd> 选择</span>
          <span><kbd class="palette-kbd">Enter</kbd> 执行</span>
          <span><kbd class="palette-kbd">Esc</kbd> 关闭</span>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.palette-backdrop {
  position: fixed;
  inset: 0;
  z-index: 4000;
  display: flex;
  justify-content: center;
  align-items: flex-start;
  padding: 12vh var(--sp-md) var(--sp-md);
  background: var(--scrim);
}
.palette {
  width: min(640px, 100%);
  max-height: 72vh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-lg);
  background: var(--bg-elevated);
  box-shadow: var(--sh-heavy);
}
.palette-search {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: var(--sp-md);
  border-bottom: 1px solid var(--line);
  color: var(--text-3);
}
.palette-input {
  flex: 1;
  min-width: 0;
  border: none;
  outline: none;
  background: transparent;
  color: var(--text-1);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
}
.palette-input::placeholder {
  color: var(--text-3);
}
.palette-list {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: var(--sp-xs);
}
.palette-group {
  padding: var(--sp-sm) var(--sp-sm) var(--sp-xs);
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.palette-item {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: 8px var(--sp-sm);
  border: 1px solid transparent;
  border-radius: var(--r-md);
  cursor: pointer;
}
.palette-item.active {
  border-color: var(--brand);
  background: var(--brand-soft);
}
.palette-item.disabled {
  opacity: 0.45;
  cursor: default;
}
.palette-ico {
  display: grid;
  place-items: center;
  width: 24px;
  height: 24px;
  flex: none;
  color: var(--text-2);
}
.palette-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
  flex: 1;
}
.palette-title {
  color: var(--text-1);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
}
.palette-hint {
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.palette-kbd {
  flex: none;
  padding: 1px 5px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: var(--bg-well);
  color: var(--text-3);
  font-family: var(--font-mono);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.palette-empty {
  padding: var(--sp-xl);
  text-align: center;
  color: var(--text-3);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.palette-foot {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-md);
  padding: var(--sp-sm) var(--sp-md);
  border-top: 1px solid var(--line);
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
.palette-foot span {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
</style>
