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
import { computed, h, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { NButton, NInput, NInputNumber, NMenu, NSelect, NSwitch } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import LogStream from "../components/LogStream.vue";
import {
  backupDb,
  checkUpdate,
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
  setSettings,
  setNameRules,
  setTheme,
  updateInfo,
} from "../api";
import { pickDirectory, copyText } from "../utils/desktop";

const active = ref("");
const logLines = ref([]);
const currentLog = ref("");
const updater = ref({
  ok: true,
  mode: "off",
  source: "dev",
  version: "",
  latestVersion: "",
  state: "off",
  message: "",
  hint: "",
});
const checkingUpdate = ref(false);
let updatePollTimer = 0;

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

/* —— 两类控件两种保存方式 ——
   开关：0/1 本身就是原子决定，反悔就是再切一下，所以切换立即写库生效。
   输入框（数字/文本）：打字过程中间值是临时的，先存本地草稿，
   点「保存」走批量接口整组一次写入。草稿只保留与当前值不同的项：
   改回原值就自动撤销脏标记，不会出现「看起来改了其实没改」。 */
const settingDraft = reactive({});
const ruleDraft = reactive({});
const saving = ref(false);

// 必须用 `in`（触发 Proxy 的 has 陷阱，被 Vue 追踪）：hasOwnProperty 走
// getOwnPropertyDescriptor，Vue 不拦截它，会导致脏标记计算属性永不失效。
const has = (source, key) => key in source;
const sameValue = (a, b) => String(a) === String(b);

function settingValue(item) {
  return has(settingDraft, item.key) ? settingDraft[item.key] : item.value;
}

function ruleValue(item) {
  return has(ruleDraft, item.key) ? ruleDraft[item.key] : item.value;
}

/** 控件类型由后端给的 type 决定，界面不自作判断；这里只记草稿，不发请求。 */
function stageSetting(item, value) {
  if (sameValue(value, item.value)) delete settingDraft[item.key];
  else settingDraft[item.key] = value;
}

function stageRule(item, value) {
  if (sameValue(value, item.value)) delete ruleDraft[item.key];
  else ruleDraft[item.key] = value;
}

const groupDirty = computed(() => {
  const group = activeGroup.value;
  if (!group) return [];
  return group.items.filter((item) => has(settingDraft, item.key)).map((item) => item.key);
});

const ruleDirty = computed(
  () => data.nameRule.items.filter((item) => has(ruleDraft, item.key)).map((item) => item.key)
);

// 「保存」「恢复默认」只对含可编辑输入项（非纯开关）的分组有意义：
// 纯开关分组（如「下载内容」6 项全是 0/1）切换即写库、永不进草稿，
// 两个按钮点了也没东西可存，留着只会让人以为开关也得点保存。
const groupHasInputs = computed(() => {
  if (activeGroup.value) return activeGroup.value.items.some((item) => item.type !== "bool");
  return active.value === "naming";
});
const canSave = computed(() => groupHasInputs.value);
const canReset = computed(() => Boolean(activeGroup.value) && groupHasInputs.value);
const hasDirty = computed(() =>
  activeGroup.value ? groupDirty.value.length > 0 : ruleDirty.value.length > 0
);

function dropGroupDraft(group) {
  for (const item of group.items) delete settingDraft[item.key];
}

function dropRuleDraft() {
  for (const item of data.nameRule.items) delete ruleDraft[item.key];
}

/** 开关切换：立即写库，成功后在该项旁闪一下「已生效」。失败时 setSetting 已弹提示。 */
const flashedKey = ref("");
let flashTimer = 0;

async function saveSwitch(item, on) {
  const result = await setSetting(item.key, on ? 1 : 0);
  if (result.ok) {
    flashedKey.value = item.key;
    clearTimeout(flashTimer);
    flashTimer = setTimeout(() => { flashedKey.value = ""; }, 1600);
  }
}

/** 保存当前分组的草稿：批量接口一次写完整组，失败时整组改动都保留。 */
async function saveGroup() {
  const group = activeGroup.value;
  if (!group || saving.value) return;
  const dirty = group.items.filter((item) => has(settingDraft, item.key));
  if (!dirty.length) return;
  saving.value = true;
  try {
    const items = Object.fromEntries(dirty.map((item) => [item.key, settingDraft[item.key]]));
    const result = await setSettings(items);
    if (result.ok) {
      for (const item of dirty) delete settingDraft[item.key];
      notify(true, "已保存", `${group.name} · ${dirty.length} 项`);
    } else {
      notify(false, "没有保存", result.error || "");
    }
  } finally {
    saving.value = false;
  }
  await refreshSettings();
}

/** 保存文件名模板。模板要过服务端的校验，走批量接口一次写完整批。 */
async function saveRules() {
  if (saving.value) return;
  const keys = ruleDirty.value;
  if (!keys.length) return;
  saving.value = true;
  const items = {};
  try {
    // 与设置项同一个套路：后端一个事务、任一非法整批拒绝。逐条 POST 时改三项
    // 要往返三次，中途失败还会留下"一半改了一半没改"的状态，用户看不出
    // 到底存进去几个。
    for (const item of data.nameRule.items) {
      if (!has(ruleDraft, item.key)) continue;
      items[item.key] = ruleDraft[item.key];
    }
    const result = await setNameRules(items);
    if (result.ok) {
      for (const key of Object.keys(items)) delete ruleDraft[key];
      notify(true, "已保存", `文件名模板 · ${Object.keys(items).length} 项`);
      if (result.warning) notify(true, "已保存（有提醒）", result.warning);
    } else {
      notify(false, "没有保存", result.error || "");
    }
  } finally {
    saving.value = false;
  }
  await refreshNameRule();
}

function saveAll() {
  return activeGroup.value ? saveGroup() : saveRules();
}

async function resetGroup() {
  const group = activeGroup.value;
  if (!group) return;
  // 只处理「当前值 ≠ 默认值」的项：与默认一致的项不碰，免得凭空造出脏标记
  const changed = group.items.filter((item) => !sameValue(item.value, item.default));
  const switches = changed.filter((item) => item.type === "bool");
  const inputs = changed.filter((item) => item.type !== "bool");
  if (!changed.length) return;
  const ok = await confirmAction(
    `把「${group.name}」恢复成默认值？`,
    `${switches.length ? `${switches.length} 个开关会立即改回默认并生效；` : ""}` +
    `${inputs.length ? `${inputs.length} 项输入框会填回出厂设置，还要点「保存」才真正生效。` : ""}`,
    "恢复默认",
    false
  );
  if (!ok) return;
  if (switches.length) {
    const items = Object.fromEntries(switches.map((item) => [item.key, item.default]));
    const result = await setSettings(items);
    if (!result.ok) notify(false, "开关未恢复", result.error || "");
  }
  for (const item of inputs) settingDraft[item.key] = item.default;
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

const UPDATE_MODE_LABEL = {
  installed: "安装版",
  notify: "便携版 / 回落版",
  off: "源码运行",
  browser: "浏览器调试",
};

const DATA_SOURCE_LABEL = {
  installed: "用户数据目录（%APPDATA%）",
  portable: "程序目录下的 data",
  fallback: "用户目录（程序目录不可写）",
  dev: "项目目录",
  browser: "浏览器调试",
};

const updateModeLabel = computed(
  () => UPDATE_MODE_LABEL[updater.value.mode] || updater.value.mode || "未知"
);

const dataSourceLabel = computed(
  () => DATA_SOURCE_LABEL[updater.value.source] || updater.value.source || "未知"
);

const updateStateLabel = computed(() => {
  const state = updater.value.state;
  if (checkingUpdate.value || state === "checking") return "检查中";
  return {
    off: "不检查",
    idle: "待检查",
    latest: "已是最新",
    available: updater.value.mode === "installed" ? "发现新版，下载中" : "发现新版",
    downloaded: "等待重启安装",
    unavailable: "不可用",
    error: "检查失败",
  }[state] || state || "未知";
});

const canCheckUpdate = computed(() => (
  !checkingUpdate.value
  && ["installed", "notify"].includes(updater.value.mode)
  && !["off", "unavailable"].includes(updater.value.state)
));

const updateDetail = computed(
  () => updater.value.message || updater.value.hint || "暂无更新状态。"
);

function normalizeUpdater(snapshot = {}) {
  return {
    ok: snapshot.ok !== false,
    mode: String(snapshot.mode || "off"),
    source: String(snapshot.source || "dev"),
    version: String(snapshot.version || ""),
    latestVersion: String(snapshot.latestVersion || ""),
    state: String(snapshot.state || "idle"),
    message: String(snapshot.message || ""),
    hint: String(snapshot.hint || ""),
  };
}

function stopUpdatePoll() {
  if (!updatePollTimer) return;
  clearTimeout(updatePollTimer);
  updatePollTimer = 0;
}

function scheduleUpdatePoll() {
  stopUpdatePoll();
  if (active.value !== "diagnostics") return;
  if (updater.value.mode !== "installed") return;
  if (!["checking", "available"].includes(updater.value.state)) return;
  updatePollTimer = setTimeout(async () => {
    await loadUpdateInfo();
  }, 2000);
}

async function loadUpdateInfo() {
  const snapshot = normalizeUpdater(await updateInfo());
  if (active.value !== "diagnostics") return;
  updater.value = snapshot;
  scheduleUpdatePoll();
}

async function doCheckUpdate() {
  if (!canCheckUpdate.value) return;
  stopUpdatePoll();
  checkingUpdate.value = true;
  updater.value = normalizeUpdater({
    ...updater.value,
    state: "checking",
    message: "正在检查更新…",
  });
  try {
    updater.value = normalizeUpdater(await checkUpdate());
  } finally {
    checkingUpdate.value = false;
    scheduleUpdatePoll();
  }
}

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

/** 离开当前分区时，草稿里的改动会被丢弃 —— 必须问一句，别让用户白改。 */
let reverting = false;

function labelOf(key) {
  if (key === "naming") return "文件名模板";
  const matched = /^group:(\d+)$/.exec(key);
  const group = matched ? data.settings.groups[Number(matched[1])] : null;
  return group ? group.name : "当前分区";
}

function pendingOf(key) {
  if (key === "naming") return ruleDirty.value.length;
  const matched = /^group:(\d+)$/.exec(key);
  const group = matched ? data.settings.groups[Number(matched[1])] : null;
  return group ? group.items.filter((item) => has(settingDraft, item.key)).length : 0;
}

watch(active, async (value, prev) => {
  if (reverting) {
    // 刚刚拒绝了离开，这次是回滚触发的一次，不再重复追问
    reverting = false;
  } else if (prev && prev !== value) {
    const pending = pendingOf(prev);
    if (pending) {
      const leave = await confirmAction(
        "有改动没有保存",
        `「${labelOf(prev)}」还有 ${pending} 项没保存，离开会丢弃。`,
        "丢弃改动",
        true
      );
      if (!leave) {
        reverting = true;
        active.value = prev;
        return;
      }
      if (prev === "naming") dropRuleDraft();
      else {
        const matched = /^group:(\d+)$/.exec(prev);
        if (matched) dropGroupDraft(data.settings.groups[Number(matched[1])]);
      }
    }
  }

  if (value === "diagnostics") {
    refreshLogs();
    refreshSystemInfo();
    loadUpdateInfo();
    autoLoadLatestLog();
    stopUptimeTimer();
    uptimeTimer = setInterval(refreshSystemInfo, 5000);
  } else {
    stopUptimeTimer();
    stopUpdatePoll();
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

/* 从左侧导航离开设置页：与页内切分区同一套拦截，别让用户白改。 */
onBeforeRouteLeave(async () => {
  const pending = pendingOf(active.value);
  if (!pending) return true;
  const leave = await confirmAction(
    "有改动没有保存",
    `「${labelOf(active.value)}」还有 ${pending} 项没保存，离开会丢弃。`,
    "丢弃改动",
    true
  );
  if (!leave) return false;
  if (active.value === "naming") dropRuleDraft();
  else {
    const matched = /^group:(\d+)$/.exec(active.value);
    if (matched) dropGroupDraft(data.settings.groups[Number(matched[1])]);
  }
  return true;
});

onUnmounted(() => {
  stopUptimeTimer();
  stopUpdatePoll();
  clearTimeout(flashTimer);
});
</script>

<template>
  <div class="page" data-page="settings">
    <div class="head">
      <h1 class="t-h2">设置</h1>
      <span class="t-aux t-dim">开关改完立即生效；输入框改动点「保存」才写入配置库</span>
    </div>

    <div class="body">
      <aside class="side">
        <n-menu
          v-model:value="active" :options="menuOptions" :indent="14"
          :node-props="menuNodeProps" data-test="settings-menu"
        />
      </aside>

      <section class="panel" :class="{ compact: active !== 'diagnostics' }">
        <div class="panel-head">
          <span class="t-h3">{{ heading }}</span>
          <div class="head-ops">
            <span v-if="hasDirty" class="dirty-hint">有未保存的改动</span>
            <n-button
              v-if="canSave" size="small" type="primary" :disabled="!hasDirty"
              :loading="saving" data-test="settings-save" @click="saveAll"
            >
              <template #icon><AppIcon name="save" :size="14" /></template>
              保存
            </n-button>
            <n-button v-if="canReset" quaternary size="small" data-test="settings-reset" @click="resetGroup">
              <template #icon><AppIcon name="refresh" :size="14" /></template>
              恢复默认
            </n-button>
          </div>
        </div>

        <!-- 内容区自己滚动：面板高度跟窗口走，标题栏和保存按钮永远可见。
             早年整页滚动，窗口一矮内容就顶出面板边框（用户实际反馈过）。 -->
        <div class="panel-body">
        <!-- 普通设置分组 -->
        <div v-if="activeGroup" class="items">
          <div v-for="item in activeGroup.items" :key="item.key" class="item" :data-key="item.key">
            <div class="item-text">
              <span class="item-label">{{ item.label }}</span>
              <span class="item-hint">{{ item.hint || item.key }}</span>
            </div>
            <div class="item-control">
              <template v-if="item.type === 'bool'">
                <span v-if="flashedKey === item.key" class="applied-hint">已生效</span>
                <n-switch
                  :value="Boolean(item.value)" size="small"
                  @update:value="(value) => saveSwitch(item, value)"
                />
              </template>
              <n-input-number
                v-else-if="item.type === 'integer'"
                :value="Number(settingValue(item))" size="small" style="width: 140px"
                :min="item.min ?? undefined" :max="item.max ?? undefined"
                :show-button="false"
                @update:value="(value) => value !== null && stageSetting(item, value)"
              />
              <div v-else-if="item.key === 'save_dir'" class="flex gap-2">
                <n-input
                  :value="String(settingValue(item) ?? '')" size="small" style="width: 300px"
                  :spellcheck="false"
                  @update:value="(value) => stageSetting(item, value)"
                />
                <n-button
                  size="small"
                  @click="async () => { const p = await pickDirectory(); if (p) stageSetting(item, p); }"
                >
                  选择
                </n-button>
              </div>
              <n-input
                v-else
                :value="String(settingValue(item) ?? '')" size="small" style="width: 300px"
                :spellcheck="false"
                @update:value="(value) => stageSetting(item, value)"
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
                :value="String(ruleValue(item) ?? '')" size="small" class="flex-1"
                :status="has(ruleDraft, item.key) ? undefined
                  : item.error ? 'error' : item.warning ? 'warning' : undefined"
                :spellcheck="false"
                @update:value="(value) => stageRule(item, value)"
              />
              <n-button size="small" quaternary @click="stageRule(item, item.default)">
                恢复默认
              </n-button>
            </div>
            <div class="preview">
              <span class="t-dim">效果预览</span>
              <span class="mono">{{ item.preview || "—" }}</span>
            </div>
            <!-- 校验与预览都在服务端，草稿态下这两样都还是"上次保存的结果" -->
            <div v-if="has(ruleDraft, item.key)" class="msg warn">
              改动还没保存，上面的预览与校验要等保存后才更新
            </div>
            <div v-else-if="item.error" class="msg err">{{ item.error }}</div>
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

          <div class="update-box" data-test="update-section">
            <div class="update-head">
              <div>
                <div class="update-title">软件更新</div>
                <div class="update-sub">安装版自动下载，便携版下载整份新包替换</div>
              </div>
              <n-button
                size="small" type="primary" secondary
                :loading="checkingUpdate" :disabled="!canCheckUpdate"
                data-test="update-check" @click="doCheckUpdate"
              >
                <template #icon><AppIcon name="refresh" :size="14" /></template>
                检查更新
              </n-button>
            </div>
            <div class="update-meta">
              <span class="kv"><i>当前版本</i><b>{{ updater.version || "—" }}</b></span>
              <span class="kv"><i>安装形态</i><b>{{ updateModeLabel }}</b></span>
              <span class="kv"><i>数据位置</i><b>{{ dataSourceLabel }}</b></span>
              <span class="kv"><i>更新状态</i><b data-test="update-status" :data-state="updater.state">{{ updateStateLabel }}</b></span>
            </div>
            <div class="update-message" :class="{ error: updater.state === 'error' }">
              {{ updateDetail }}
            </div>
            <div v-if="updater.hint" class="update-hint">{{ updater.hint }}</div>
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
                :lines="logLines" fill :title="currentLog || '日志'"
                :clearable="false"
              />
            </div>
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
  height: 100%;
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
  align-items: stretch;
  flex: 1;
  min-height: 0;
}
.side {
  width: 168px;
  flex: none;
  /* 分类卡也跟内容走：整窗高时它下半截是一大块空卡片，
     右侧面板改了之后两张卡的底边就再也对不上（见 .panel.compact）。 */
  align-self: flex-start;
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
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  padding: var(--sp-lg);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
}
/*
  设置分组的内容常常很少（「外观」只有一项、6 个开关的分组也就四百来像素），
  面板一律通高的话，卡片下半截就是一整块空底（2026-10-04 的
  docs/images/ui-settings-light.png：一整屏白卡片里躺着一条下拉）。
  所以除「数据与诊断」外面板都改成跟着内容走。
  max-height:100% 是安全绳：分组内容超过窗口时仍然按窗口封顶，
  多出来的部分照旧由 .panel-body 自己滚，不会退回"整页滚动顶破边框"那版。
  「数据与诊断」必须留着通高 —— 日志区靠 flex:1 吃剩余空间。
*/
.panel.compact {
  align-self: flex-start;
  max-height: 100%;
}
/* 内容区自己滚：标题与保存按钮固定，下面多长都不顶破面板 */
.panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}
.items {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  padding-bottom: var(--sp-sm);
  border-bottom: 1px solid var(--line);
}
.head-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
}
/* 「有未保存的改动」：保存按钮已经置灰，这行字负责说清为什么 */
.dirty-hint {
  font-size: var(--fs-note);
  color: var(--warn);
}
/* 开关立即写库成功后闪一下，明确告诉用户不用再去点「保存」 */
.applied-hint {
  margin-right: var(--sp-sm);
  font-size: var(--fs-note);
  color: var(--ok);
}
.item-control {
  display: inline-flex;
  align-items: center;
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
/* 面板高度跟窗口走：固定区块（摘要/路径/操作）在上，日志区吃掉剩余高度。
   窗口再矮也是日志区先缩，缩到底才会轮到面板滚动。 */
.diag {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
}
.strip {
  flex: none;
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
  flex: none;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}
.update-box {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
.update-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
}
.update-title {
  color: var(--text-1);
  font-size: var(--fs-body);
}
.update-sub,
.update-hint {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.update-meta {
  display: flex;
  flex-wrap: wrap;
  gap: 4px var(--sp-lg);
}
.update-message {
  color: var(--text-2);
  font-size: var(--fs-aux);
}
.update-message.error {
  color: var(--err);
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
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-sm);
}
.logs {
  flex: 1;
  min-height: 150px;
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
  min-height: 0;
  overflow-y: auto;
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
  min-height: 0;
  display: flex;
  flex-direction: column;
}

/* -------------------------------------------------- 响应式：窄窗堆叠 */
@media (max-width: 820px) {
  .body {
    flex-direction: column;
  }
  .side {
    width: 100%;
    flex: none;
  }
  .panel {
    flex: 1;
  }
  .logs {
    flex-direction: column;
  }
  .log-side {
    width: 100%;
    flex: none;
  }
  .log-files {
    max-height: 180px;
  }
  .path-row {
    flex-wrap: wrap;
  }
}
</style>
