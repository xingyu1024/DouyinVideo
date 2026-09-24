<script setup>
/**
 * 设置 —— 左侧分类导航 + 右侧表单。
 *
 * 上一版把 22 项设置平铺在一页里、还显示字段名当说明；这版按用途分组，
 * 每项都写成一句人话，并给每个分类一个「恢复默认」。
 *
 * 「诊断」是从原来的独立日志页降级来的：内核版本、路径、数据库备份、
 * 日志文件与内容都在这里，属于"出问题时才看"的内容。
 */
import { computed, h, onMounted, onUnmounted, ref, watch } from "vue";
import { NButton, NInput, NInputNumber, NMenu, NSelect, NSwitch } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import LogStream from "../components/LogStream.vue";
import {
  backupDb,
  clearCookies,
  clearRecords,
  confirmAction,
  data,
  notify,
  openPath,
  readLog,
  refreshLogs,
  refreshNameRule,
  refreshSettings,
  refreshSystemInfo,
  session,
  setSetting,
  setNameRule,
  setTheme,
} from "../api";
import { pickDirectory, copyText } from "../utils/desktop";

const active = ref("");
const logLines = ref([]);
const currentLog = ref("");

/**
 * 菜单项额外挂一个 data-test。n-menu 不会把任意属性透传到 DOM 上，
 * 但它提供 nodeProps 回调；而设置页的分组数由后端决定，
 * "第几个菜单项"这种定位方式会随配置变化而错位。
 */
function menuNodeProps(option) {
  return { "data-test": `nav-${String(option.key || "").replace(":", "-")}` };
}

const menuOptions = computed(() => [
  ...data.settings.groups.map((group, index) => ({
    label: group.name,
    key: `group:${index}`,
    icon: () => h(AppIcon, { name: groupIcon(group.name), size: 15 }),
  })),
  { label: "文件名模板", key: "naming", icon: () => h(AppIcon, { name: "docs", size: 15 }) },
  { label: "外观", key: "appearance", icon: () => h(AppIcon, { name: "theme", size: 15 }) },
  { label: "数据与诊断", key: "diagnostics", icon: () => h(AppIcon, { name: "bug", size: 15 }) },
]);

function groupIcon(name) {
  if (name.includes("内容")) return "download";
  if (name.includes("采集")) return "filter";
  if (name.includes("并发")) return "server";
  if (name.includes("路径")) return "folder";
  if (name.includes("日志")) return "terminal";
  return "settings";
}

const activeGroup = computed(() => {
  const matched = /^group:(\d+)$/.exec(active.value);
  if (!matched) return null;
  return data.settings.groups[Number(matched[1])] || null;
});

const heading = computed(() => {
  if (activeGroup.value) return activeGroup.value.name;
  return {
    naming: "文件名模板", appearance: "外观", diagnostics: "数据与诊断",
  }[active.value] || "";
});

/** 设置项的控件类型由后端给的 type 决定，界面不自作判断。 */
function onSettingChange(item, value) {
  setSetting(item.key, value).then((result) => {
    if (result.ok) {
      item.value = result.value;
      notify(true, "已保存", item.label);
    } else {
      refreshSettings();
      notify(false, "保存失败", result?.error || "");
    }
  });
}

async function resetGroup() {
  const group = activeGroup.value;
  if (!group) return;
  const ok = await confirmAction(
    `把「${group.name}」恢复成默认值？`,
    `${group.items.length} 项都会被改回出厂设置。`,
    "恢复默认",
    false
  );
  if (!ok) return;
  for (const item of group.items) {
    await setSetting(item.key, item.default);
  }
  await refreshSettings();
  notify(true, "已恢复默认", group.name);
}

// ---------------------------------------------------------------- 文件名模板

function onNameRuleChange(item, value) {
  setNameRule(item.key, value).then((result) => {
    if (result.ok) {
      item.value = result.value;
      notify(true, "已保存", item.label);
    } else {
      refreshNameRule();
      notify(false, "保存失败", result?.error || "");
    }
  });
}

// ---------------------------------------------------------------- 诊断

const info = computed(() => session.system);

/**
 * 两条紧凑摘要行（R2 版式）：运行状态一条、数据概况一条。
 * 数值全部来自 system/info（后端现成字段），日志份数来自 /api/logs。
 */
const RUN_STATS = computed(() => [
  { label: "内核", value: info.value.version || "—" },
  { label: "配置库", value: `v${info.value.schema || "—"}` },
  { label: "端口", value: `${info.value.port || "—"} / ${info.value.cdp_port || "—"}` },
  { label: "Cookie", value: `${info.value.cookies ?? 0} 条` },
  { label: "已运行", value: `${Math.round(info.value.uptime || 0)} 秒` },
]);

const DATA_STATS = computed(() => [
  { label: "主页档案", value: info.value.authors ?? 0 },
  { label: "清单条目", value: info.value.list ?? 0 },
  { label: "下载记录", value: info.value.records ?? 0 },
  { label: "任务历史", value: info.value.runs ?? 0 },
  { label: "日志文件", value: `${data.logs.rows.length} 份` },
]);

/** 路径行：mono 展示 + 复制；目录类再给「打开」。配置文件不给打开（避免用无关程序打开 .db）。 */
const PATHS = computed(() => [
  { label: "配置文件", value: info.value.db || "—", open: false },
  { label: "保存目录", value: info.value.save_dir || "—", open: true },
  { label: "日志目录", value: info.value.log_dir || "—", open: true },
]);

async function copyPath(value) {
  const ok = await copyText(value);
  notify(ok, ok ? "已复制" : "复制失败", value);
}

async function doBackup() {
  const result = await backupDb();
  if (result.ok) refreshSystemInfo();
}

async function askClearRecords() {
  const ok = await confirmAction(
    "清空全部下载记录？",
    "清空后下次任务会重新下载这些作品（磁盘文件不会被删，可能出现重复文件）。",
    "清空",
    true
  );
  if (!ok) return;
  await clearRecords();
  refreshSystemInfo();
}

async function askClearCookies() {
  const ok = await confirmAction(
    "清空全部 Cookie？",
    `当前有 ${info.value.cookies ?? 0} 条。清空后下次运行需要重新登录。`,
    "清空",
    true
  );
  if (!ok) return;
  await clearCookies();
  refreshSystemInfo();
}

/** 日志行形如 `2026-09-24 00:42:40 INFO  [MainThread] xxx`，解析成结构化行。 */
const LOG_LINE = /^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\s+(\w+)\s+(.*)$/;

function parseLines(raw) {
  return raw.map((text, index) => {
    const matched = LOG_LINE.exec(text);
    if (matched) {
      return {
        id: index,
        ts: matched[1].slice(11),
        level: matched[2].toLowerCase(),
        text: matched[3],
      };
    }
    return { id: index, ts: "", level: "info", text };
  });
}

async function loadLog(name) {
  const result = await readLog(name, 500);
  if (!result.ok) {
    notify(false, "读不了这个日志", result.error || "");
    return;
  }
  currentLog.value = result.name;
  logLines.value = parseLines(result.lines || []);
}

/**
 * 进诊断区就自动载入最新一份日志，不再出现"选择一个日志文件"的空态；
 * 同时每 5 秒刷新一次运行信息，让「已运行」是活的。离开分区就停表。
 */
let uptimeTimer = 0;

function stopUptimeTimer() {
  if (uptimeTimer) {
    clearInterval(uptimeTimer);
    uptimeTimer = 0;
  }
}

async function autoLoadLatestLog() {
  if (currentLog.value) return;
  const rows = data.logs.rows;
  if (!rows.length) return;
  await loadLog(data.logs.current || rows[0].name);
}

watch(active, (value) => {
  if (value === "diagnostics") {
    refreshLogs();
    refreshSystemInfo();
    autoLoadLatestLog();
    stopUptimeTimer();
    uptimeTimer = setInterval(refreshSystemInfo, 5000);
  } else {
    stopUptimeTimer();
  }
});

onMounted(async () => {
  await Promise.all([refreshSettings(), refreshNameRule(), refreshSystemInfo()]);
  if (!active.value) {
    active.value = data.settings.groups.length ? "group:0" : "diagnostics";
  }
  refreshLogs();
  autoLoadLatestLog();
});

onUnmounted(stopUptimeTimer);
</script>

<template>
  <div class="page" data-page="settings">
    <div class="head">
      <h1 class="t-h2">设置</h1>
      <span class="t-aux t-dim">改动即时生效并写入配置库</span>
    </div>

    <div class="body">
      <aside class="side">
        <n-menu
          v-model:value="active" :options="menuOptions" :indent="14"
          :node-props="menuNodeProps" data-test="settings-menu"
        />
      </aside>

      <section class="panel">
        <div class="panel-head">
          <span class="t-h3">{{ heading }}</span>
          <n-button v-if="activeGroup" quaternary size="small" @click="resetGroup">
            <template #icon><AppIcon name="refresh" :size="14" /></template>
            恢复默认
          </n-button>
        </div>

        <!-- 普通设置分组 -->
        <div v-if="activeGroup" class="items">
          <div v-for="item in activeGroup.items" :key="item.key" class="item" :data-key="item.key">
            <div class="item-text">
              <span class="item-label">{{ item.label }}</span>
              <span class="item-hint">{{ item.hint || item.key }}</span>
            </div>
            <div class="item-control">
              <n-switch
                v-if="item.type === 'bool'"
                :value="Boolean(item.value)" size="small"
                @update:value="(value) => onSettingChange(item, value ? 1 : 0)"
              />
              <n-input-number
                v-else-if="item.type === 'integer'"
                :value="Number(item.value)" size="small" style="width: 140px"
                :min="item.min ?? undefined" :max="item.max ?? undefined"
                :show-button="false"
                @update:value="(value) => value !== null && onSettingChange(item, value)"
              />
              <div v-else-if="item.key === 'save_dir'" class="flex gap-2">
                <n-input
                  :value="String(item.value ?? '')" size="small" style="width: 300px"
                  :spellcheck="false"
                  @update:value="(value) => onSettingChange(item, value)"
                />
                <n-button
                  size="small"
                  @click="async () => { const p = await pickDirectory(); if (p) onSettingChange(item, p); }"
                >
                  选择
                </n-button>
              </div>
              <n-input
                v-else
                :value="String(item.value ?? '')" size="small" style="width: 300px"
                :spellcheck="false"
                @update:value="(value) => onSettingChange(item, value)"
              />
            </div>
          </div>
        </div>

        <!-- 文件名模板 -->
        <div v-else-if="active === 'naming'" class="items">
          <div class="tip-box">
            模板里可用：<span class="mono">{{ data.nameRule.placeholders.join("  ") }}</span>
          </div>
          <div v-for="item in data.nameRule.items" :key="item.key" class="item column">
            <div class="item-text">
              <span class="item-label">{{ item.label }}</span>
              <span class="item-hint">{{ item.hint }}</span>
            </div>
            <div class="flex items-center gap-2">
              <n-input
                :value="String(item.value ?? '')" size="small" class="flex-1"
                :status="item.error ? 'error' : item.warning ? 'warning' : undefined"
                :spellcheck="false"
                @update:value="(value) => onNameRuleChange(item, value)"
              />
              <n-button size="small" quaternary @click="onNameRuleChange(item, item.default)">
                恢复默认
              </n-button>
            </div>
            <div class="preview">
              <span class="t-dim">效果预览</span>
              <span class="mono">{{ item.preview || "—" }}</span>
            </div>
            <div v-if="item.error" class="msg err">{{ item.error }}</div>
            <div v-else-if="item.warning" class="msg warn">{{ item.warning }}</div>
          </div>
        </div>

        <!-- 外观 -->
        <div v-else-if="active === 'appearance'" class="items">
          <div class="item">
            <div class="item-text">
              <span class="item-label">主题</span>
              <span class="item-hint">深色适合长时间使用，浅色适合白天或投屏</span>
            </div>
            <div class="item-control">
              <n-select
                :value="session.theme" size="small" style="width: 160px"
                :options="[{ label: '深色', value: 'dark' }, { label: '浅色', value: 'light' }]"
                data-test="theme-select"
                @update:value="setTheme"
              />
            </div>
          </div>
        </div>

        <!-- 数据与诊断 -->
        <div v-else class="diag" data-test="diag-panel">
          <div class="strip">
            <span v-for="s in RUN_STATS" :key="s.label" class="kv">
              <i>{{ s.label }}</i><b>{{ s.value }}</b>
            </span>
          </div>
          <div class="strip">
            <span v-for="s in DATA_STATS" :key="s.label" class="kv">
              <i>{{ s.label }}</i><b>{{ s.value }}</b>
            </span>
          </div>

          <div class="paths">
            <div v-for="p in PATHS" :key="p.label" class="path-row">
              <span class="path-label">{{ p.label }}</span>
              <span class="path-value mono" :title="p.value">{{ p.value }}</span>
              <n-button quaternary size="tiny" @click="copyPath(p.value)">
                <template #icon><AppIcon name="copy" :size="13" /></template>
                复制
              </n-button>
              <n-button v-if="p.open" quaternary size="tiny" @click="openPath(p.value)">
                <template #icon><AppIcon name="openFolder" :size="13" /></template>
                打开
              </n-button>
            </div>
          </div>

          <div class="ops">
            <n-button size="small" type="primary" secondary @click="doBackup">
              <template #icon><AppIcon name="save" :size="14" /></template>
              备份配置库
            </n-button>
            <span class="flex-1" />
            <n-button size="small" quaternary type="error" @click="askClearCookies">
              <template #icon><AppIcon name="key" :size="14" /></template>
              清空 Cookie
            </n-button>
            <n-button size="small" quaternary type="error" @click="askClearRecords">
              <template #icon><AppIcon name="delete" :size="14" /></template>
              清空下载记录
            </n-button>
          </div>

          <div class="logs">
            <aside class="log-side">
              <div class="log-side-head">
                <span>日志文件</span>
                <span class="t-dim">{{ data.logs.rows.length }} 份</span>
              </div>
              <div class="log-files">
                <button
                  v-for="file in data.logs.rows" :key="file.name"
                  class="log-file" :class="{ active: currentLog === file.name }"
                  @click="loadLog(file.name)"
                >
                  <span class="mono clip">{{ file.name }}</span>
                  <span class="log-size">{{ Math.round(file.size / 1024) }} KB</span>
                </button>
                <div v-if="!data.logs.rows.length" class="t-note t-dim" style="padding: 10px 12px">
                  还没有日志文件
                </div>
              </div>
            </aside>
            <div class="log-main">
              <LogStream
                :lines="logLines" height="296px" :title="currentLog || '日志'"
                :clearable="false"
              />
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
/* flex 链上每一层都必须 min-height: 0 才能让内容正确滚动 */
.page {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  flex: 1;
  min-height: 0;
  padding: var(--sp-lg) var(--sp-xl) var(--sp-xl);
  overflow: auto;
}
.head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-md);
  flex: none;
}
.body {
  display: flex;
  gap: var(--sp-lg);
  align-items: flex-start;
  flex: none;
}
.side {
  width: 168px;
  flex: none;
  padding: var(--sp-xs) 0;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
}
/* 选中态与侧栏导航统一：品牌色软底 + 品牌色文字，不用实心红底 */
.side :deep(.n-menu-item-content--selected) {
  background: var(--brand-soft) !important;
  color: var(--brand-text) !important;
}
.side :deep(.n-menu-item-content--selected .n-menu-item-content__icon) {
  color: var(--brand-text) !important;
}
.panel {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  padding: var(--sp-lg);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: var(--sp-sm);
  border-bottom: 1px solid var(--line);
}
.items {
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-lg);
  padding: var(--sp-md) 0;
  border-bottom: 1px solid var(--line);
}
.item:last-child {
  border-bottom: none;
}
.item.column {
  flex-direction: column;
  align-items: stretch;
  gap: var(--sp-sm);
}
.item-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.item-label {
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  color: var(--text-1);
}
.item-hint {
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  color: var(--text-3);
}
.item-control {
  flex: none;
}
.preview {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  font-size: var(--fs-aux);
  color: var(--text-2);
}
.msg {
  font-size: var(--fs-aux);
}
.msg.err {
  color: var(--err);
}
.msg.warn {
  color: var(--warn);
}
.tip-box {
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
  color: var(--text-2);
  font-size: var(--fs-aux);
}
.info-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-sm) var(--sp-xl);
  padding-bottom: var(--sp-sm);
}
.info-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  font-size: var(--fs-aux);
  min-width: 0;
}
.info-value {
  color: var(--text-1);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.log-list {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-sm);
}
.log-file {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  max-width: 320px;
  padding: 5px 10px;
  border: 1px solid var(--line);
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: all var(--mo-fast) var(--ease);
}
.log-file:hover {
  color: var(--text-1);
  border-color: var(--line-strong);
}
.log-file.active {
  color: var(--brand-text);
  border-color: var(--brand);
  background: var(--brand-soft);
}

/* -------------------------------------------------- 数据与诊断（R2 版式） */
.diag {
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
}
.strip {
  display: flex;
  flex-wrap: wrap;
  gap: 4px var(--sp-lg);
  padding: var(--sp-sm) var(--sp-md);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
.kv {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  font-size: var(--fs-aux);
}
.kv i {
  font-style: normal;
  color: var(--text-3);
}
.kv b {
  font-weight: var(--fw-medium);
  color: var(--text-1);
}
.paths {
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}
.path-row {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding: 6px var(--sp-md);
  border-bottom: 1px solid var(--line);
  min-width: 0;
}
.path-row:last-child {
  border-bottom: none;
}
.path-label {
  flex: none;
  width: 64px;
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.path-value {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-2);
  font-size: var(--fs-aux);
}
.ops {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
}
.logs {
  display: flex;
  align-items: stretch;
  gap: var(--sp-md);
  min-width: 0;
}
.log-side {
  flex: 0 1 260px;
  min-width: 180px;
  display: flex;
  flex-direction: column;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}
.log-side-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 6px var(--sp-md);
  border-bottom: 1px solid var(--line);
  font-size: var(--fs-aux);
  color: var(--text-2);
}
.log-files {
  flex: 1;
  overflow-y: auto;
  max-height: 330px;
}
.log-file {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-sm);
  width: 100%;
  padding: 6px var(--sp-md);
  border: none;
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
  background: var(--brand-soft);
  color: var(--brand-text);
}
.log-file .log-size {
  flex: none;
  color: var(--text-3);
  font-size: var(--fs-note);
}
.log-main {
  flex: 1;
  min-width: 0;
}

/* -------------------------------------------------- 响应式：窄窗堆叠 */
@media (max-width: 820px) {
  .body {
    flex-direction: column;
  }
  .side {
    width: 100%;
  }
  .logs {
    flex-direction: column;
  }
  .log-side {
    width: 100%;
  }
  .log-files {
    max-height: 180px;
  }
  .path-row {
    flex-wrap: wrap;
  }
}
</style>
