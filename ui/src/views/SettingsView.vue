<script setup>
/**
 * 设置 —— 贴边导航列 + 右侧 Bento 面板。
 *
 * 上一版把 22 项设置平铺在一页里、还显示字段名当说明；这版按用途分组，
 * 每项都写成一句人话，并给每个分类一个「恢复默认」。
 *
 * P5（2026-10-06）改两件事：① 左侧从「飘在面板旁边的一张浮动小卡」换成贴到
 * 内容区左沿的导航列，材质与外壳侧栏同一块（`--bg-surface` + 右侧发丝线 +
 * 选中品牌浅底）—— 导航是这页的骨架，不该长得像一张便签；② 右侧改成 Bento：
 * 开关项两列、输入项跨满一行。「下载内容」6 个开关竖成一列要占 600px，
 * 两列排后省掉一半，面板下半截那块空底也跟着没了。
 *
 * 「诊断」是从原来的独立日志页降级来的：内核版本、路径、数据库备份、
 * 日志文件与内容都在这里，属于"出问题时才看"的内容。它保留通高，因为日志区
 * 要吃掉剩余高度；其余分区按内容收（`docs/ui.md` §2 的既有约束）。
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { onBeforeRouteLeave, useRoute } from "vue-router";
import { NButton, NInput, NInputNumber, NSelect, NSwitch } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import LogFilePanel from "../components/LogFilePanel.vue";
import GlowBorder from "../components/inspira/GlowBorder.vue";
import TextShimmer from "../components/inspira/TextShimmer.vue";
import {
  backupDb,
  canCheck,
  checking,
  clearCookies,
  clearRecords,
  confirmAction,
  data,
  dialogOpen,
  fmt,
  hasNews,
  motionPref,
  notify,
  openPath,
  readLog,
  refreshLogs,
  refreshNameRule,
  refreshSettings,
  refreshSystemInfo,
  runUpdateCheck,
  session,
  setDensity,
  setMotion,
  setSetting,
  setSettings,
  setNameRules,
  setTheme,
  task,
  taskbarHidden,
  taskbarTall,
  update,
} from "../api";
import { appMetrics, inDesktop, pickDirectory, copyText } from "../utils/desktop";

const route = useRoute();
const active = ref("");
const logLines = ref([]);
const currentLog = ref("");

/** 命令面板可直达某个分区：/settings?section=appearance 或 group-0。 */
function applySectionFromRoute() {
  const raw = String(route.query.section || "");
  if (!raw) return;
  const key = raw.startsWith("group-") ? `group:${raw.slice(6)}` : raw;
  if (navItems.value.some((item) => item.key === key)) active.value = key;
}

function groupIcon(name) {
  if (name.includes("内容")) return "download";
  if (name.includes("采集")) return "filter";
  if (name.includes("并发")) return "server";
  if (name.includes("路径")) return "folder";
  if (name.includes("日志")) return "terminal";
  return "settings";
}

/** 内核把「日志」也归在设置分组里；它属于「应用与外观」，且有自己的日志面板。 */
function isLogGroup(group) {
  return Boolean(group && String(group.name || "").includes("日志"));
}

/**
 * 导航项。`data-test` 直接写死在按钮上：分组数由后端决定，
 * "第几项"这种定位方式会随配置变化而错位，所以锚点跟着分区的 key 走。
 * 两段小标题：采集/下载相关的内核分组归「采集与下载」；日志分组与界面自己的
 * 三项归「应用与外观」（原型同款顺序：日志、文件名模板、外观、数据与诊断）。
 */
const navItems = computed(() => {
  const groups = data.settings.groups.map((group, index) => ({
    key: `group:${index}`,
    label: group.name,
    icon: groupIcon(group.name),
    count: group.items.length,
    log: isLogGroup(group),
  }));
  const capture = groups.filter((item) => !item.log);
  const application = [
    ...groups.filter((item) => item.log),
    { key: "naming", label: "文件名模板", icon: "docs", count: data.nameRule.items.length },
    { key: "appearance", label: "外观", icon: "theme", count: 3 },
    { key: "diagnostics", label: "数据与诊断", icon: "bug", count: 7 },
  ];
  if (capture.length) capture[0].section = "采集与下载";
  if (application.length) application[0].section = "应用与外观";
  return [...capture, ...application];
});

const activeGroup = computed(() => {
  const matched = /^group:(\d+)$/.exec(active.value);
  if (!matched) return null;
  return data.settings.groups[Number(matched[1])] || null;
});

const activeLogGroup = computed(() =>
  activeGroup.value && isLogGroup(activeGroup.value) ? activeGroup.value : null
);

const heading = computed(() => {
  if (activeGroup.value) return activeGroup.value.name;
  return {
    naming: "文件名模板", appearance: "外观", diagnostics: "数据与诊断",
  }[active.value] || "";
});

/**
 * 分区副标题：一句人话，说这个分区管什么。
 *
 * 与 `groupIcon` 同一套匹配法（后端给的分组名只保证"是中文"，不保证是哪个词），
 * 匹配不上就不写 —— 副标题是多给一句，缺了不影响任何事。
 */
const GROUP_SUBS = [
  ["内容", "决定哪些作品会落进库里"],
  ["采集", "决定怎么滚、滚多久"],
  ["网络", "端口、并发与调试开关"],
  ["路径", "文件落到哪个盘、哪个目录"],
  ["日志", "留多详细、留多久；日志文件可以直接查看"],
];

const panelSub = computed(() => {
  if (activeGroup.value) {
    const hit = GROUP_SUBS.find(([key]) => activeGroup.value.name.includes(key));
    return hit ? hit[1] : "";
  }
  return {
    naming: "下载文件的名字怎么拼",
    appearance: "主题、密度与动效",
    diagnostics: "内核版本、路径、备份与日志",
  }[active.value] || "";
});

const panelMeta = computed(() => {
  if (activeGroup.value) {
    return `${activeGroup.value.items.length} 项 · ${groupHasInputs.value ? "输入项要点保存" : "改完即时生效"}`;
  }
  if (active.value === "naming") return `${data.nameRule.items.length} 项 · 输入项要点保存`;
  if (active.value === "appearance") return "3 项 · 改完即时生效";
  return "";
});

/* —— 外观三档 ——
   这三项都是"点一下整屏就变了"的即时决定，与开关同一类，所以直接复用段控件
   （`.seg`：井底 + 选中那枚抬起来），不给它们输入框和保存按钮。
   主题与密度是令牌层的两个开关（theme/apply.js + theme/naive.js 两边同源），
   动效那一档落在 `html[data-motion]` 上，见 theme/motion.js。 */
const THEMES = [
  { value: "dark", label: "深色", name: "夜航", sub: "暗色 · 默认" },
  { value: "light", label: "浅色", name: "晨光", sub: "浅色 · 白天 / 投屏" },
];
const DENSITIES = [
  { value: "compact", label: "紧凑" },
  { value: "comfortable", label: "舒适" },
];
const MOTIONS = [
  { value: "full", label: "完整" },
  { value: "reduce", label: "减弱" },
];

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

/** 日志级别的下拉选项：与内核 LOG_LEVELS 同一套四档。 */
const LOG_LEVEL_OPTIONS = ["DEBUG", "INFO", "WARN", "ERROR"].map((value) => ({
  label: value,
  value,
}));

function stepRange(item) {
  const low = item.min == null ? 0 : Number(item.min);
  const high = item.max == null ? 365 : Number(item.max);
  return [Number.isFinite(low) ? low : 0, Number.isFinite(high) ? high : 365];
}

function clampStep(item, value) {
  const [low, high] = stepRange(item);
  const num = Math.round(Number(value));
  const safe = Number.isFinite(num) ? num : low;
  return Math.min(high, Math.max(low, safe));
}

/** 日志保留天数的 −/+：与输入框共用一份草稿，改完仍需保存。 */
function stepSetting(item, delta) {
  const current = Number(settingValue(item));
  const base = Number.isFinite(current) ? current : Number(item.value) || 0;
  stageSetting(item, clampStep(item, base + delta));
}

function onStepInput(item, event) {
  const raw = String(event.target.value ?? "").trim();
  if (raw === "") return;
  const parsed = Number(raw);
  if (!Number.isFinite(parsed)) return;
  const next = clampStep(item, parsed);
  if (String(next) !== raw) event.target.value = String(next);
  stageSetting(item, next);
}

function onStepBlur(item, event) {
  event.target.value = String(clampStep(item, settingValue(item)));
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
const pendingCount = computed(() =>
  activeGroup.value ? groupDirty.value.length : ruleDirty.value.length
);
const hasDirty = computed(() => pendingCount.value > 0);

/** 放弃当前分区的草稿：只清本地草稿，不碰已保存的配置（与离开设置页时选「丢弃改动」同一条路）。 */
function discardDraft() {
  if (active.value === "naming") dropRuleDraft();
  else if (activeGroup.value) dropGroupDraft(activeGroup.value);
}

/** 底部浮动保存条要让开走带条：判据与 AppShell 的 dockBottom / TaskBar 挂载条件一致。 */
const taskbarLift = computed(() => {
  if (taskbarHidden.value || (!task.running && !task.stoppedRun)) return "0px";
  return `var(${taskbarTall.value ? "--transport-h-tall" : "--transport-h"})`;
});

/**
 * 面板下沿那条读数。
 *
 * 设置页天生"内容少、面板高"：这一档只排得下几行，底下必然空出一大截。
 * 这条读数把下沿交代清楚（这个分区眼下是什么状态），让那块空白有个落点 ——
 * 它是机架上的铭牌，不是装饰：每一项都是这个分区自己算出来的数。
 * 「改动过」按"与默认值不同"数，一眼能看出这个分区被调过哪几项。
 */
const footStats = computed(() => {
  const group = activeGroup.value;
  if (group) {
    const changed = group.items.filter((item) => !sameValue(item.value, item.default)).length;
    return [
      { k: "项数", v: group.items.length },
      { k: "改动过", v: changed },
      { k: "未保存", v: groupDirty.value.length },
    ];
  }
  if (active.value === "naming") {
    return [
      { k: "模板项", v: data.nameRule.items.length },
      { k: "未保存", v: ruleDirty.value.length },
    ];
  }
  if (active.value === "appearance") {
    return [
      { k: "主题", v: session.theme === "dark" ? "深色" : "浅色" },
      { k: "密度", v: session.density === "compact" ? "紧凑" : "舒适" },
      { k: "动效", v: motionPref.value === "reduce" ? "减弱" : "完整" },
    ];
  }
  // 「数据与诊断」不给读数条：它自己的面板里已经有一整条运行摘要
  return [];
});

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

/* ------------------------------------------------------- 进程内存读数（T12）
 *
 * 用户报"内存高"时，界面上此前一个数都没有 —— 只能另起探针按 pid 去采。
 * 这里把外壳的几块（主进程 / 界面 / GPU，外加辅助进程）直接摆出来。
 *
 * 三条规矩：
 *  1. 只在「数据与诊断」这一页开着时采（3 秒一次），切走或卸载立刻停 ——
 *     常驻动画预算是 0，常驻定时器同理；
 *  2. 只读、拿不到就显示「—」，不弹错（浏览器调试、老外壳没有这条通道）；
 *  3. 口径是**工作集**（与运行与排查 §9 的探针同口径），不是 RSS。
 */
const MEMORY_POLL_MS = 3000;
/** Electron 的进程类型 → 界面上的说法。Utility 之类一律归「其它」。 */
const MEMORY_TYPE_LABEL = { Browser: "主进程", Tab: "界面", GPU: "GPU" };
const MEMORY_ORDER = ["主进程", "界面", "GPU", "其它"];

const memory = ref(null);
const memoryAt = ref("");
let memoryTimer = null;

const MEMORY_ROWS = computed(() => {
  const groups = new Map();
  for (const item of memory.value?.processes || []) {
    const label = MEMORY_TYPE_LABEL[item.type] || "其它";
    const current = groups.get(label) || { label, workingSet: 0, peak: 0 };
    current.workingSet += item.workingSet || 0;
    current.peak += item.peak || 0;
    groups.set(label, current);
  }
  return MEMORY_ORDER.filter((label) => groups.has(label)).map((label) => {
    const row = groups.get(label);
    return {
      label,
      value: fmt.fmtBytes(row.workingSet),
      detail: row.peak ? `峰值 ${fmt.fmtBytes(row.peak)}` : "",
    };
  });
});

const MEMORY_TOTAL = computed(() =>
  memory.value?.ok ? fmt.fmtBytes(memory.value.total || 0) : "—");

async function pullMemory() {
  const result = await appMetrics();
  memory.value = result;
  if (!result?.at) return;
  const at = new Date(result.at);
  memoryAt.value = Number.isNaN(at.getTime())
    ? ""
    : at.toLocaleTimeString("zh-CN", { hour12: false });
}

function stopMemory() {
  if (memoryTimer) {
    clearInterval(memoryTimer);
    memoryTimer = null;
  }
}

/** 只在诊断页活着时跑（见上面三条规矩第 1 条）。 */
function startMemory() {
  stopMemory();
  if (!inDesktop) return;
  pullMemory();
  memoryTimer = setInterval(pullMemory, MEMORY_POLL_MS);
}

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
  () => UPDATE_MODE_LABEL[update.mode] || update.mode || "未知"
);

const dataSourceLabel = computed(
  () => DATA_SOURCE_LABEL[update.source] || update.source || "未知"
);

const updateStateLabel = computed(() => {
  const state = update.state;
  if (checking.value || state === "checking") return "检查中";
  return {
    off: "不检查",
    idle: "待检查",
    latest: "已是最新",
    // 安装版不再"发现即下载"：要用户点「立即更新」，所以这里不能说下载中
    available: update.mode === "installed" ? "发现新版，待确认" : "发现新版",
    downloading: "下载中",
    downloaded: "等待重启安装",
    unavailable: "不可用",
    error: "检查失败",
  }[state] || state || "未知";
});

const updateDetail = computed(
  () => update.message || update.hint || "暂无更新状态。"
);

/** 有新版待处理时给个入口，把挂在 AppShell 上的那个更新弹框叫出来。 */
function openUpdateDialog() {
  dialogOpen.value = true;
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

let logSeq = 0;

async function loadLog(name) {
  const seq = ++logSeq;
  const result = await readLog(name, 500);
  if (seq !== logSeq) return;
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

async function autoLoadLatestLog({ refresh = false } = {}) {
  const rows = data.logs.rows;
  if (!rows.length) {
    currentLog.value = "";
    logLines.value = [];
    return;
  }
  if (currentLog.value && rows.some((row) => row.name === currentLog.value)) {
    if (refresh) await loadLog(currentLog.value);
    return;
  }
  const preferred = rows.some((row) => row.name === data.logs.current)
    ? data.logs.current
    : rows[0].name;
  await loadLog(preferred);
}

function isLogView(key) {
  const matched = /^group:(\d+)$/.exec(key || "");
  const group = matched ? data.settings.groups[Number(matched[1])] : null;
  return isLogGroup(group);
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
    autoLoadLatestLog();
    stopUptimeTimer();
    uptimeTimer = setInterval(refreshSystemInfo, 5000);
  } else if (isLogView(value)) {
    stopUptimeTimer();
    await refreshLogs();
    await autoLoadLatestLog({ refresh: true });
  } else {
    stopUptimeTimer();
  }
});

/* 诊断内存读数：进分区开、离开关（常驻定时器一个都不留）。 */
watch(active, (value) => {
  if (value === "diagnostics") startMemory();
  else stopMemory();
}, { immediate: true });
onUnmounted(stopMemory);

onMounted(async () => {
  await Promise.all([refreshSettings(), refreshNameRule(), refreshSystemInfo()]);
  applySectionFromRoute();
  if (!active.value) {
    active.value = data.settings.groups.length ? "group:0" : "diagnostics";
  }
  refreshLogs();
  autoLoadLatestLog();
});

watch(() => route.query.section, applySectionFromRoute);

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
  clearTimeout(flashTimer);
});
</script>

<template>
  <div class="page" data-page="settings">
    <div class="head">
      <h1 class="t-h1"><TextShimmer>设置</TextShimmer></h1>
      <span class="t-aux t-dim">开关改完立即生效；输入框改动点「保存」才写入配置库</span>
    </div>

    <div class="body">
      <nav class="rail" data-test="settings-menu">
        <template v-for="item in navItems" :key="item.key">
          <span v-if="item.section" class="rail-sec">{{ item.section }}</span>
          <button
            type="button" class="rail-item" :class="{ active: active === item.key }"
            :data-test="`nav-${item.key.replace(':', '-')}`"
            :aria-current="active === item.key ? 'true' : undefined"
            @click="active = item.key"
          >
            <span class="rail-ico"><AppIcon :name="item.icon" :size="15" /></span>
            <span class="clip rail-label">{{ item.label }}</span>
            <span class="rail-count">{{ item.count }}</span>
          </button>
        </template>
      </nav>

      <section
        class="panel"
        :class="{ 'is-diag': active === 'diagnostics', 'is-log': Boolean(activeLogGroup) }"
        data-test="settings-panel"
      >
        <GlowBorder :duration="18" :width="1" :opacity="0.2" />
        <div class="panel-head">
          <div class="panel-id">
            <span class="t-h3">{{ heading }}</span>
            <span v-if="panelSub" class="panel-sub">{{ panelSub }}</span>
          </div>
          <div class="head-ops">
            <span v-if="panelMeta" class="panel-meta">{{ panelMeta }}</span>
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
        <!-- 日志：三项参数 + 运行日志（原型同款：左文件列表、右正文）。
             参数区仍走同一套草稿保存，日志区只看已落盘文件，不掺实时流的工具栏。 -->
        <div v-if="activeLogGroup" class="rack rack-fill log-rack" data-test="log-panel">
          <div class="items">
            <div
              v-for="item in activeLogGroup.items" :key="item.key" class="item wide"
              :data-key="item.key"
            >
              <div class="item-text">
                <span class="item-label">{{ item.label }}</span>
                <span class="item-hint">{{ item.hint || item.key }}</span>
              </div>
              <div class="item-control">
                <n-select
                  v-if="item.key === 'log_level'"
                  :value="String(settingValue(item) ?? 'INFO').toUpperCase()"
                  :options="LOG_LEVEL_OPTIONS"
                  size="small" class="ctl-select"
                  @update:value="(value) => stageSetting(item, value)"
                />
                <div v-else-if="item.key === 'log_keep_days'" class="stepper-wrap">
                  <div class="stepper">
                    <button
                      type="button" aria-label="减少"
                      @click="stepSetting(item, -1)"
                    >−</button>
                    <input
                      :value="Number(settingValue(item))" type="number" inputmode="numeric"
                      :min="item.min ?? 0" :max="item.max ?? 365"
                      :aria-label="item.label"
                      @input="onStepInput(item, $event)"
                      @blur="onStepBlur(item, $event)"
                    />
                    <button
                      type="button" aria-label="增加"
                      @click="stepSetting(item, 1)"
                    >+</button>
                  </div>
                  <span class="unit">天</span>
                </div>
                <n-input
                  v-else
                  :value="String(settingValue(item) ?? '')" size="small" class="ctl-text"
                  :spellcheck="false"
                  @update:value="(value) => stageSetting(item, value)"
                />
              </div>
            </div>
          </div>

          <div class="logsec" data-test="log-section">
            <div class="logsec-head">
              <span class="logsec-ico"><AppIcon name="terminal" :size="15" /></span>
              <span>运行日志</span>
              <small v-if="data.logs.rows.length">
                共 {{ data.logs.rows.length }} 份 ·
                {{ currentLog ? "最新一份已自动载入" : "等待载入" }}
              </small>
              <small v-else>暂无日志文件</small>
            </div>
            <LogFilePanel
              :files="data.logs.rows" :current="currentLog" :lines="logLines"
              @select="loadLog"
            />
          </div>
        </div>

        <!-- 普通设置分组：机架单元。分组头横贯一条，下面是一行行参数 -->
        <div v-else-if="activeGroup" class="rack rack-fill">
          <div class="items">
            <div
              v-for="item in activeGroup.items" :key="item.key" class="item"
              :class="{ wide: item.type !== 'bool' }" :data-key="item.key"
            >
              <div class="item-text">
                <span class="item-label">{{ item.label }}</span>
                <span class="item-hint">{{ item.hint || item.key }}</span>
              </div>
              <div class="item-control">
                <template v-if="item.type === 'bool'">
                  <span v-if="flashedKey === item.key" class="applied-hint">已生效</span>
                  <n-switch
                    :value="Boolean(item.value)"
                    @update:value="(value) => saveSwitch(item, value)"
                  />
                </template>
                <n-input-number
                  v-else-if="item.type === 'integer'"
                  :value="Number(settingValue(item))" size="small" class="ctl-num"
                  :min="item.min ?? undefined" :max="item.max ?? undefined"
                  :show-button="false"
                  @update:value="(value) => value !== null && stageSetting(item, value)"
                />
                <div v-else-if="item.key === 'save_dir'" class="dir-row">
                  <n-input
                    :value="String(settingValue(item) ?? '')" size="small" class="ctl-text"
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
                  :value="String(settingValue(item) ?? '')" size="small" class="ctl-text"
                  :spellcheck="false"
                  @update:value="(value) => stageSetting(item, value)"
                />
              </div>
            </div>
          </div>
        </div>

        <!-- 文件名模板：同一个机架单元版式，只是每一行要竖着放（标签 / 输入 / 预览） -->
        <div v-else-if="active === 'naming'" class="rack">
          <div class="items">
            <div class="tip-box">
              <span class="tip-lead">模板里可用</span>
              <code v-for="token in data.nameRule.placeholders" :key="token" class="tk">{{ token }}</code>
            </div>
            <div v-for="item in data.nameRule.items" :key="item.key" class="item column wide">
              <div class="item-text">
                <span class="item-label">{{ item.label }}</span>
                <span class="item-hint">{{ item.hint }}</span>
              </div>
              <div class="dir-row">
                <n-input
                  :value="String(ruleValue(item) ?? '')" size="small" class="flex-1"
                  :status="has(ruleDraft, item.key) ? undefined
                    : item.error ? 'error' : item.warning ? 'warning' : undefined"
                  :spellcheck="false"
                  @update:value="(value) => stageRule(item, value)"
                />
                <n-button size="small" @click="stageRule(item, item.default)">
                  恢复默认
                </n-button>
              </div>
              <div class="preview">
                <span class="t-dim">效果预览</span>
                <span class="mono preview-val">{{ item.preview || "—" }}</span>
              </div>
              <!-- 校验与预览都在服务端，草稿态下这两样都还是"上次保存的结果" -->
              <div v-if="has(ruleDraft, item.key)" class="msg warn">
                改动还没保存，上面的预览与校验要等保存后才更新
              </div>
              <div v-else-if="item.error" class="msg err">{{ item.error }}</div>
              <div v-else-if="item.warning" class="msg warn">{{ item.warning }}</div>
            </div>
          </div>
        </div>

        <!-- 外观：三项都是"点一下整屏就变"，与开关同一类，所以用段控件、不给保存 -->
        <div v-else-if="active === 'appearance'" class="rack">
          <div class="items">
            <div class="item">
              <div class="item-text">
                <span class="item-label">主题</span>
                <span class="item-hint">深色适合长时间使用，浅色适合白天或投屏</span>
              </div>
              <!-- 主题不是普通档位：直接把两套主题各画成一张缩略预览卡（原型同款）。
                   data-test / data-theme / .seg-item 锚点保留，脚本与测试照旧能点。 -->
              <div class="themepick" data-test="theme-seg" role="group" aria-label="主题">
                <button
                  v-for="opt in THEMES" :key="opt.value" type="button"
                  class="seg-item tcard" :class="[opt.value, { active: session.theme === opt.value }]"
                  :data-theme="opt.value" :aria-pressed="session.theme === opt.value"
                  @click="setTheme(opt.value)"
                >
                  <span class="tprev" aria-hidden="true">
                    <i class="tbar b1" /><i class="tbar b2" /><i class="tbar b3" /><i class="tbar b4" />
                  </span>
                  <span class="tname">{{ opt.name }}</span>
                  <span class="tsub">{{ opt.sub }}</span>
                </button>
              </div>
            </div>
            <div class="item">
              <div class="item-text">
                <span class="item-label">密度</span>
                <span class="item-hint">行高、控件高与面板内距一起变，表格与卡片同步</span>
              </div>
              <div class="seg appearance-seg" data-test="density-seg" role="group" aria-label="密度">
                <button
                  v-for="opt in DENSITIES" :key="opt.value" type="button"
                  class="seg-item" :class="{ active: session.density === opt.value }"
                  :data-density="opt.value" :aria-pressed="session.density === opt.value"
                  @click="setDensity(opt.value)"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>
            <div class="item">
              <div class="item-text">
                <span class="item-label">动效</span>
                <span class="item-hint">「减弱」只停动作，不停信息：脊、进度、状态照旧</span>
              </div>
              <div class="seg appearance-seg" data-test="motion-seg" role="group" aria-label="动效">
                <button
                  v-for="opt in MOTIONS" :key="opt.value" type="button"
                  class="seg-item" :class="{ active: motionPref === opt.value }"
                  :data-motion="opt.value" :aria-pressed="motionPref === opt.value"
                  @click="setMotion(opt.value)"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>
            <div class="item wide band-note">
              三项都即时生效，不用重启。「减弱」与系统里的动效偏好是「或」的关系：
              Windows 的「设置 → 辅助功能 → 视觉效果 → 动画效果」关掉时，这里没开也会降级。
            </div>
          </div>
        </div>

        <!-- 数据与诊断：上半区放性能与运行读数（摘要 / 内存 / 路径 / 更新 / 操作），
             下半区通栏放运行日志（复用日志页的 LogFilePanel，文件列表 + 正文）。 -->
        <div v-else class="diag" data-test="diag-panel">
          <div class="diag-top">
            <section class="diag-perf" data-test="diag-perf">
              <div class="perf-head">
                <div class="perf-title">性能与运行</div>
                <div class="perf-sub">内核读数每 5 秒刷新 · 进程内存每 3 秒采样</div>
              </div>
              <div class="perf-body">
                <div class="perf-stats">
                  <div class="stat-block">
                    <div class="stat-block-title">运行状态</div>
                    <div class="stat-grid">
                      <div v-for="s in RUN_STATS" :key="s.label" class="stat">
                        <span class="stat-label">{{ s.label }}</span>
                        <b class="stat-value num" :title="String(s.value)">{{ s.value }}</b>
                      </div>
                    </div>
                  </div>
                  <div class="stat-block">
                    <div class="stat-block-title">数据概况</div>
                    <div class="stat-grid">
                      <div v-for="s in DATA_STATS" :key="s.label" class="stat">
                        <span class="stat-label">{{ s.label }}</span>
                        <b class="stat-value num" :title="String(s.value)">{{ s.value }}</b>
                      </div>
                    </div>
                  </div>
                </div>

                <!-- 进程内存读数（T12）：只读、3 秒采一次、只在本页可见时采 -->
                <div class="mem-box" data-test="mem-readout">
                  <div class="mem-head">
                    <span class="mem-title">进程内存</span>
                    <span class="mem-sub">工作集 · 打开本页时每 3 秒采一次</span>
                  </div>
                  <div v-if="MEMORY_ROWS.length" class="mem-rows">
                    <div v-for="row in MEMORY_ROWS" :key="row.label" class="mem-row">
                      <span class="mem-label">{{ row.label }}</span>
                      <b class="num mem-value">{{ row.value }}</b>
                      <span class="mem-peak num">{{ row.detail }}</span>
                    </div>
                  </div>
                  <div v-else class="mem-empty">读不到进程读数（浏览器调试下没有这条通道）</div>
                  <div class="mem-foot">
                    合计 <b class="num">{{ MEMORY_TOTAL }}</b>
                    <span v-if="memoryAt" class="mem-stamp">· 采样于 {{ memoryAt }}</span>
                  </div>
                </div>
              </div>
            </section>

            <div class="diag-meta">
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
                    <div class="update-sub">安装版可就地下载并重启安装，便携版下载整份新包替换</div>
                  </div>
                  <div class="flex items-center gap-2">
                    <n-button
                      v-if="hasNews" size="small" type="primary"
                      data-test="update-open" @click="openUpdateDialog"
                    >
                      查看详情
                    </n-button>
                    <n-button
                      size="small" type="primary" secondary
                      :loading="checking" :disabled="!canCheck"
                      data-test="update-check" @click="runUpdateCheck"
                    >
                      <template #icon><AppIcon name="refresh" :size="14" /></template>
                      检查更新
                    </n-button>
                  </div>
                </div>
                <div class="update-meta">
                  <span class="kv"><i>当前版本</i><b>{{ update.version || "—" }}</b></span>
                  <span class="kv"><i>安装形态</i><b>{{ updateModeLabel }}</b></span>
                  <span class="kv"><i>数据位置</i><b>{{ dataSourceLabel }}</b></span>
                  <span class="kv"><i>更新状态</i><b data-test="update-status" :data-state="update.state">{{ updateStateLabel }}</b></span>
                </div>
                <div class="update-message" :class="{ error: update.state === 'error' }">
                  {{ updateDetail }}
                </div>
                <div v-if="update.hint" class="update-hint">{{ update.hint }}</div>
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
          </div>

          <section class="diag-log" data-test="diag-log">
            <div class="logsec-head">
              <span class="logsec-ico"><AppIcon name="terminal" :size="15" /></span>
              <span>运行日志</span>
              <small v-if="data.logs.rows.length">
                共 {{ data.logs.rows.length }} 份 ·
                {{ currentLog ? "最新一份已自动载入" : "等待载入" }}
              </small>
              <small v-else>暂无日志文件</small>
            </div>
            <LogFilePanel
              :files="data.logs.rows" :current="currentLog" :lines="logLines"
              fill @select="loadLog"
            />
          </section>
        </div>
        </div>

        <!-- 下沿读数条：这个分区眼下的状态。
             面板通高、参数行按自身高度排，底下必然空出一截；这条钉在下沿，
             把那段空白交代成"机架的下半部分"，而不是一张没填满的卡。 -->
        <footer v-if="footStats.length" class="rack-foot" data-test="settings-readout">
          <span v-for="stat in footStats" :key="stat.k" class="rk">
            <i>{{ stat.k }}</i><b class="num">{{ stat.v }}</b>
          </span>
          <span class="rack-foot-note">暗色与亮色共用同一套语义化颜色角色</span>
        </footer>
      </section>
    </div>

    <!-- 底部浮动保存条（原型同款）：只在当前分区有未保存草稿时出现。
         头部那套「有未保存的改动 + 保存 + 恢复默认」原样保留（脚本与测试锚点都在它上面），
         这条是把「改完要记得保存」推到视线落点上，并多给一个一键「放弃」。 -->
    <div
      v-if="hasDirty" class="savebar" role="status" aria-live="polite"
      :style="{ '--sb-lift': taskbarLift }" data-test="settings-savebar"
    >
      <span class="sb-text">已修改 <b class="num">{{ pendingCount }}</b> 项 · 未保存</span>
      <button type="button" class="sb-ghost" data-test="savebar-discard" @click="discardDraft">放弃</button>
      <n-button
        size="small" type="primary" :loading="saving"
        data-test="savebar-save" @click="saveAll"
      >
        保存更改
      </n-button>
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
  padding: 24px 30px 26px;
  overflow: auto;
}
.head {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
  flex: none;
}
.body {
  display: flex;
  gap: var(--sp-md);
  align-items: flex-start;
  flex: 1;
  min-height: 0;
}
/* ------------------------------------------------------ 导航卡（P11） */
/* 材质与右侧面板同一块：--bg-surface + 1px 边框 + 圆角，选中项品牌浅底 + 品牌色文字。
   P11 之前这一列是**贴边出血**的一条：左 / 下用负外距把 .page 的内距退回去，
   整列直接接到内容区边沿、只剩右侧一道发丝线。可右边面板早已是一张内嵌卡片 ——
   一边卡片、一边色带，两栏就不是同一层的东西了（用户原话「这块要用卡片包起来」）。
   现在两边都是卡：`.body` 的两栏 = 两张同材质的卡 + 页底色作缝，读法是"两张并排的
   工作面"，而不是"一条侧栏贴着一条内容"。
   两栏都 align-items: stretch 通高（.body 的默认），导航卡下半截空着 —— 这是对的，
   真实的机架侧板本来就只在上半截挂东西，空的那段由卡片自己的边框交代。
   overflow-y: auto 留着：窄窗口里条目排不下时它自己滚，别把 .page 顶破。 */
.rail {
  position: relative;
  display: flex;
  flex-direction: column;
  gap: 2px;
  width: 190px;
  flex: none;
  min-height: 0;
  padding: 12px 10px;
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  border: 1px solid var(--card-outline);
  border-radius: var(--r-lg);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--panel-shadow);
  overflow-y: auto;
}
.rail-item {
  position: relative;
  display: flex;
  align-items: center;
  gap: 10px;
  min-height: 34px;
  padding: 0 8px;
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  text-align: left;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.rail-item:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
/* 选中项：中性抬一档底 + 加粗字 + 左侧辅助青竖条（原型口径）。
   不给整块刷品牌浅底 —— 左边竖条与图标已经是"当前在哪"的信号，
   再铺一层红底会和右侧的品牌主按钮抢同一块注意力。 */
.rail-item.active {
  background: var(--bg-elevated);
  color: var(--text-1);
  font-weight: var(--fw-semibold);
}
.rail-item.active::before {
  content: "";
  position: absolute;
  left: 0;
  top: 8px;
  bottom: 8px;
  width: 3px;
  border-radius: 3px;
  background: var(--alt);
  box-shadow: 0 0 8px var(--glow-alt);
}
.rail-item.active .rail-ico {
  color: var(--alt);
}
.rail-label {
  flex: 1;
  min-width: 0;
}
.rail-count {
  flex: none;
  color: var(--text-3);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  font-variant-numeric: tabular-nums;
}
.rail-item.active .rail-count {
  color: var(--text-2);
}
.rail-item:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.rail-ico {
  flex: none;
  display: inline-flex;
}
/* 内核给的设置分组 ↔ 界面自己的三项：用两行小标题分段，读起来是"两类东西"
   而不是一长串八项。 */
.rail-sec {
  flex: none;
  padding: 8px 9px 4px;
  color: var(--text-3);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
  font-weight: var(--fw-semibold);
  letter-spacing: 0.13em;
  user-select: none;
}
.rail-sec:first-child {
  padding-top: 2px;
}
.panel {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  max-height: 100%;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  padding: 18px 22px 16px;
  border: 1px solid var(--card-outline);
  border-radius: var(--r-lg);
  background: var(--glass);
  background-color: var(--surface-glass);
  backdrop-filter: blur(18px) saturate(140%);
  -webkit-backdrop-filter: blur(18px) saturate(140%);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--panel-shadow);
}
.panel.is-diag {
  flex: 1;
  height: 100%;
  max-height: none;
  padding: 0;
  gap: 0;
  overflow: hidden;
}
.panel.is-diag .panel-head {
  padding: 18px 22px 14px;
}
/*
  面板通高、宽度**铺满**（P10 起；P5~P9 是通高 + 宽度收 940）。

  940 那条上限当初量的是阅读长度 —— 1148px 的面板里，一行开关的标签与开关之间
  能塞进一整段说明文字，「初始页面」那种输入框会被推到 1100px 之外去贴右边界。
  但它在 1440 的窗口上就留下了"左边一块、右边一大片空"，与记录页、清单页那两处
  是同一个病根：留白不该靠"把内容收窄"来消，该让内容真的铺开。
  所以改成铺满，同时把"参数行"换回"卡片"、`.items` 换成 auto-fill 网格 ——
  宽出来的地方自动多排一列，单格宽度由 minmax 的下限守住，不会被拉爆
  （见 .items 与 .item 的说明）。

  高度照旧跟窗口走、多出来的部分由 .panel-body 自己滚，不会退回"整页滚动顶破
  面板边框"那一版。
*/
/* 内容区自己滚：标题与保存按钮固定，下面多长都不顶破面板 */
.panel-body {
  flex: 0 1 auto;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
}
.panel.is-diag .panel-body {
  flex: 1;
  min-height: 0;
  overflow: hidden;
}
/* ------------------------------------------------------ 机架分区
   一个分区 = 一个机架单元：横贯的分组头（图标 + 名 + 项数 + 一道延伸到底的
   发丝线），下面是一行行参数。分区的名字在外层 rail 上已经选过一次，这里再写
   一遍是因为面板可能被单独截出去看（截图、投屏），那时它得知道自己是谁。 */
.rack {
  flex: none;
  display: flex;
  flex-direction: column;
}
.rack-fill {
  flex: 1;
  min-height: 0;
}
/* 单列高密度参数行：标签与说明在左、控件在右，行与行之间只用一道发丝线。 */
.rack-fill .items {
  flex: none;
  align-content: start;
  gap: 0;
}
.rack-fill .item {
  min-height: 60px;
  padding: 12px 4px;
  border: none;
  border-radius: 0;
  border-bottom: 1px solid var(--line);
  background: transparent;
  box-shadow: none;
}

/* ------------------------------------------------------ 日志（原型同款）
   面板内不留内距：标题、参数行、运行日志与下沿读数都贴到面板边，
   运行日志头与文件列用 --bg-hover 铺一层，正文落在 --bg-well 井里。 */
.panel.is-log {
  padding: 0;
  gap: 0;
  overflow: hidden;
}
.panel.is-log .panel-head {
  padding: 18px 22px 14px;
}
.panel.is-log .panel-body {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
}
.panel.is-log .log-rack {
  flex: none;
}
.panel.is-log .log-rack .item {
  padding: 12px 22px;
}
.panel.is-log .rack-foot {
  flex: none;
  padding: 12px 22px;
  border-top: 1px solid var(--line);
  background: var(--bg-hover);
}
.ctl-select {
  width: 150px;
}
.stepper-wrap {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-sm);
}
.stepper {
  display: inline-flex;
  align-items: center;
  height: 32px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-well);
  overflow: hidden;
  transition: border-color var(--mo-fast) var(--ease), box-shadow var(--mo-fast) var(--ease);
}
.stepper:focus-within {
  border-color: var(--brand);
  box-shadow: 0 0 0 3px var(--brand-soft);
}
.stepper button {
  display: grid;
  place-items: center;
  width: 30px;
  height: 100%;
  border: none;
  background: transparent;
  color: var(--text-3);
  font-family: var(--font-display);
  font-size: var(--fs-body);
  line-height: 1;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.stepper button:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.stepper button:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.stepper input {
  width: 46px;
  height: 100%;
  padding: 0;
  border: none;
  border-left: 1px solid var(--line);
  border-right: 1px solid var(--line);
  background: transparent;
  color: var(--text-1);
  font-family: var(--font-display);
  font-size: var(--fs-aux);
  font-variant-numeric: tabular-nums;
  text-align: center;
  outline: none;
  -moz-appearance: textfield;
  appearance: textfield;
}
.stepper input::-webkit-outer-spin-button,
.stepper input::-webkit-inner-spin-button {
  -webkit-appearance: none;
  margin: 0;
}
.unit {
  min-width: 16px;
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.logsec {
  display: flex;
  flex-direction: column;
  min-width: 0;
  margin-top: var(--sp-sm);
  border-top: 1px solid var(--line);
}
.logsec-head {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-sm);
  padding: 13px 22px 11px;
  border-bottom: 1px solid var(--line);
  background: var(--bg-hover);
  color: var(--text-2);
  font-size: var(--fs-aux);
  font-weight: var(--fw-semibold);
}
.logsec-ico {
  display: inline-flex;
  color: var(--text-3);
}
.logsec-head small {
  margin-left: auto;
  color: var(--text-3);
  font-size: var(--fs-note);
  font-weight: var(--fw-regular);
}
.rack-fill .item:last-child {
  border-bottom: none;
}
.rack-fill .item::before {
  display: none;
}
.rack-fill .item:hover,
.rack-fill .item:focus-within {
  background: color-mix(in srgb, var(--brand) 4%, transparent);
  box-shadow: none;
}
.rack-head {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  padding-bottom: var(--sp-sm);
  color: var(--text-3);
}
.rack-line {
  flex: 1;
  height: 1px;
  background: var(--line);
}
.rack-count {
  color: var(--text-3);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
/* 下沿读数条：这个分区眼下的状态。它是机架上的铭牌，不是装饰 —— 每一项都是
   这个分区自己算出来的数（项数 / 改动过的 / 还没保存的）。 */
.rack-foot {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 4px var(--sp-lg);
  padding-top: var(--sp-sm);
  border-top: 1px solid var(--line);
}
.rk {
  display: inline-flex;
  align-items: baseline;
  gap: 5px;
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.rk i {
  font-style: normal;
  color: var(--text-3);
}
.rk b {
  font-weight: var(--fw-medium);
  color: var(--text-1);
}
.rack-foot-note {
  margin-left: auto;
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}

/* ------------------------------------------------------ 设置项（单列高密度行） */
.items {
  flex: none;
  display: grid;
  grid-template-columns: minmax(0, 1fr);
  gap: 0;
  padding-bottom: 0;
}
.items > .tip-box,
.items > .band-note {
  grid-column: 1 / -1;
}
.item {
  position: relative;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-lg);
  min-width: 0;
  padding: 12px 4px;
  border-bottom: 1px solid var(--line);
  background: transparent;
  transition: background var(--mo-fast) var(--ease);
}
.item:last-child {
  border-bottom: none;
}
.item:hover,
.item:focus-within {
  background: color-mix(in srgb, var(--brand) 4%, transparent);
}
.item.column {
  flex-direction: column;
  align-items: stretch;
  gap: 10px;
  padding: 14px 4px;
}
.item.column .item-text {
  flex-direction: row;
  align-items: baseline;
  gap: var(--sp-sm);
  flex-wrap: wrap;
}
.item .item-label {
  font-weight: var(--fw-medium);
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
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  color: var(--text-3);
}
.item-control {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
/* 输入项：控件保持紧凑宽度、贴右对齐（原型口径：文本 256px、数字 112px）。
   旧版让控件 flex:1 吃满剩余宽度，1440 下「INFO」这种短值会被拉成 520px 的横条，
   标签与控件之间隔着一整片空白，看着像没排完。 */
.item.wide .item-control {
  flex: none;
  min-width: 0;
  justify-content: flex-end;
}
.ctl-num {
  width: 112px;
  flex: none;
}
.ctl-text {
  width: 256px;
  flex: none;
  max-width: none;
}
.item.wide .item-text {
  max-width: 52%;
}
.dir-row {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
  flex: 1;
}
/* 目录选择行（save_dir）：输入框略宽一点给路径留位置，仍与右侧按钮贴在一起 */
.item-control .dir-row {
  flex: none;
}
.item-control .dir-row .ctl-text {
  width: 300px;
}
/* 开关：选中态走辅助青渐变 + 微光（原型同款），尺寸由 naive.js 的 Switch 中号覆盖放大到 42×24 */
.item-control :deep(.n-switch--active .n-switch__rail) {
  background: linear-gradient(135deg, var(--alt), color-mix(in srgb, var(--alt) 68%, var(--bg-base)));
  box-shadow: 0 2px 10px var(--alt-soft);
}
.panel-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  padding-bottom: var(--sp-sm);
  border-bottom: 1px solid var(--line);
}
.panel-id {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
/* 分区副标题：一句人话。分组名本身是后端给的标签（"下载内容"），读完不知道它管什么 */
.panel-sub {
  color: var(--text-3);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
}
.head-ops {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
}
.panel-meta {
  color: var(--text-3);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  line-height: var(--lh-aux);
  letter-spacing: 0.02em;
  margin-right: var(--sp-sm);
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
.preview {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  font-size: var(--fs-aux);
  color: var(--text-2);
}
.preview-val {
  color: var(--alt);
  font-family: var(--font-display);
  font-size: var(--fs-aux);
  word-break: break-all;
}
/* —— 外观：主题预览卡 + 中性抬底段控件（原型口径） —— */
.themepick {
  display: flex;
  align-items: stretch;
  gap: 10px;
  flex: none;
}
.tcard {
  display: flex;
  flex-direction: column;
  align-items: stretch;
  gap: 2px;
  width: 150px;
  height: auto;
  padding: 9px;
  text-align: left;
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--surface-glass);
  color: var(--text-2);
  box-shadow: none;
  transition: border-color var(--mo-fast) var(--ease), background var(--mo-fast) var(--ease),
    box-shadow var(--mo-fast) var(--ease);
}
.tcard:hover {
  border-color: var(--line-strong);
  background: var(--bg-hover);
  color: var(--text-1);
}
.tcard.active {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--text-1);
  box-shadow: 0 0 0 1px var(--brand), 0 6px 20px -8px var(--glow-brand);
}
.tprev {
  display: flex;
  flex-direction: column;
  gap: 4px;
  height: 54px;
  margin-bottom: 6px;
  padding: 8px 8px 0;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  overflow: hidden;
}
.tcard.dark .tprev {
  background: var(--media-bg);
}
.tcard.light .tprev {
  background: var(--on-brand);
}
.tbar {
  display: block;
  height: 4px;
  border-radius: var(--r-pill);
}
.tcard.dark .b1,
.tcard.light .b1 {
  width: 38%;
  background: var(--brand);
}
.tcard.dark .b2 {
  width: 72%;
  background: color-mix(in srgb, var(--on-brand) 26%, transparent);
}
.tcard.dark .b3 {
  width: 54%;
  background: var(--alt);
}
.tcard.dark .b4 {
  width: 84%;
  background: color-mix(in srgb, var(--on-brand) 14%, transparent);
}
.tcard.light .b2 {
  width: 72%;
  background: color-mix(in srgb, var(--text-3) 32%, transparent);
}
.tcard.light .b3 {
  width: 54%;
  background: var(--alt);
}
.tcard.light .b4 {
  width: 84%;
  background: color-mix(in srgb, var(--text-3) 18%, transparent);
}
.tname {
  color: var(--text-1);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
  font-weight: var(--fw-semibold);
}
.tsub {
  color: var(--text-3);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
/* 外观里的密度 / 动效段控件：选中档是中性抬一档的浮起件，不再刷品牌实心
   （主题已经有预览卡占住品牌红，同一屏里两处红会互相抢）。 */
.appearance-seg .seg-item.active {
  background: var(--bg-elevated);
  color: var(--text-1);
  box-shadow: inset 0 1px 0 var(--edge-top), 0 1px 2px var(--well-depth);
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
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
  color: var(--text-2);
  font-size: var(--fs-aux);
}
.tip-lead {
  color: var(--text-3);
  margin-right: 2px;
}
.tk {
  padding: 2px 6px;
  border-radius: var(--r-sm);
  background: var(--bg-well);
  color: var(--alt);
  font-family: var(--font-display);
  font-size: var(--fs-note);
  line-height: var(--lh-note);
}
/* 说明带：跟设置格同一块底，但它是"读"的、不是"改"的，所以弱一档。
   不写这条的话它继承 .panel 的正文色，一整行满亮度的正文比开关还抢眼。 */
.band-note {
  align-items: flex-start;
  color: var(--text-2);
  font-size: var(--fs-aux);
  line-height: var(--lh-aux);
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
/* 诊断页上下分区：上半区是性能与运行读数，下半区通栏日志吃满剩余高度。
   窗口再矮也是日志区先缩，缩到底（min-height 300px）才轮到面板自己滚。 */
.diag {
  flex: 1;
  min-height: 0;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.diag-top {
  flex: none;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 22px;
}
.diag-perf {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 8px var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
.perf-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px var(--sp-md);
}
.perf-title {
  color: var(--text-1);
  font-size: var(--fs-body);
  font-weight: var(--fw-semibold);
}
.perf-sub {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.perf-body {
  min-width: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(300px, 400px);
  gap: var(--sp-md);
  align-items: start;
}
.perf-stats {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.stat-block {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.stat-block-title {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.stat-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 4px var(--sp-sm);
}
.stat {
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 1px;
}
.stat-label {
  flex: none;
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.stat-value {
  min-width: 0;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-1);
  font-size: var(--fs-aux);
  font-weight: var(--fw-medium);
}
.diag-meta {
  min-width: 0;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-sm);
  align-items: start;
}
.diag-log {
  flex: 1 1 0;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--line);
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
  gap: 4px;
  padding: 6px var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
/* 内存读数：与 update-box 同一档材质（贴底软底 + 发丝边），
   行用 auto-fill 排 —— 宽度不够就换行，不拉宽格子（D104）。 */
.mem-box {
  flex: none;
  display: flex;
  flex-direction: column;
  gap: var(--sp-sm);
  padding: var(--sp-sm) var(--sp-md);
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: var(--bg-hover);
}
.mem-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 2px var(--sp-md);
}
.mem-title {
  color: var(--text-1);
  font-size: var(--fs-body);
}
.mem-sub,
.mem-peak,
.mem-stamp {
  color: var(--text-3);
  font-size: var(--fs-note);
}
.mem-rows {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  gap: 4px var(--sp-md);
}
.mem-row {
  display: flex;
  align-items: baseline;
  gap: 6px;
  min-width: 0;
}
.mem-label {
  flex: none;
  width: 52px;
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.mem-value {
  color: var(--text-1);
  font-weight: var(--fw-medium);
}
.mem-empty {
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.mem-foot {
  color: var(--text-3);
  font-size: var(--fs-aux);
}
.mem-foot b {
  color: var(--text-1);
  font-weight: var(--fw-medium);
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
  padding: 3px var(--sp-md);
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

/* -------------------------------------------------- 浮动保存条（原型同款） */
.savebar {
  position: fixed;
  left: 50%;
  bottom: calc(18px + var(--sb-lift, 0px));
  transform: translateX(-50%);
  z-index: 60;
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 8px 10px 8px 16px;
  border: 1px solid var(--line-strong);
  border-radius: var(--r-pill);
  background: var(--bg-elevated);
  box-shadow: inset 0 1px 0 var(--edge-top), var(--card-shadow);
  color: var(--text-2);
  font-size: var(--fs-aux);
  white-space: nowrap;
}
.sb-text b {
  color: var(--brand-text);
  font-weight: var(--fw-semibold);
}
.sb-ghost {
  height: 28px;
  padding: 0 12px;
  border: 1px solid var(--line);
  border-radius: var(--r-pill);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: border-color var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.sb-ghost:hover {
  border-color: var(--line-strong);
  color: var(--text-1);
}
.savebar :deep(.n-button) {
  border-radius: var(--r-pill);
}

/* -------------------------------------------------- 响应式：窄窗堆叠 */
/* 桌面高度吃紧（<=880px）时诊断页上半区收紧：少留内距、更新副标题让位，
   把高度让给下半区日志；外层仍不出现滚动条。 */
@media (max-height: 880px) and (min-width: 1101px) {
  .diag-top {
    gap: 4px;
    padding: 6px 22px;
  }
  .diag-perf {
    gap: 4px;
    padding: 4px var(--sp-md);
  }
  .perf-stats {
    gap: 2px;
  }
  .stat-block {
    gap: 0;
  }
  .path-row {
    padding: 1px var(--sp-md);
  }
  .update-box {
    gap: 2px;
    padding: 4px var(--sp-md);
  }
  .update-sub {
    display: none;
  }
  .diag-log .logsec-head {
    padding: 8px 22px 7px;
  }
}
/* 中宽（<=1100）：性能卡片内部两列放不下，统计与内存改上下；路径与更新同样。
   这时内容本身就比一屏高，允许面板自己滚，日志保底 220px。 */
@media (max-width: 1100px) {
  .perf-body {
    grid-template-columns: minmax(0, 1fr);
  }
  .mem-rows {
    grid-template-columns: repeat(auto-fill, minmax(180px, 1fr));
  }
  .diag-meta {
    grid-template-columns: minmax(0, 1fr);
  }
  .panel.is-diag .panel-body {
    overflow-y: auto;
  }
  .diag-log {
    min-height: 220px;
  }
}

@media (max-width: 820px) {
  .body {
    flex-direction: column;
  }
  /* 堆叠后"竖排一列"没有意义了，改成横着滚一排。它仍是一张卡（边框与圆角沿用
     .rail 那两条），只是长宽比反了个个儿 —— 别在这儿写 border-bottom 把卡片
     改回"色带"，那正是 P11 要消掉的那个形状。 */
  .rail {
    width: auto;
    flex: none;
    flex-direction: row;
    gap: var(--sp-sm);
    padding: var(--sp-sm) var(--sp-md);
    overflow-x: auto;
    overflow-y: visible;
  }
  .rail-item {
    flex: none;
  }
  /* 横排里小标题会变成夹在按钮中间的孤立文字，和分隔线同理，直接不要。 */
  .rail-sec {
    display: none;
  }
  /* 窄窗没有"另一半"可以并排，卡片退回一列：一行两张的话每格只剩 300px 出头，
     说明文字会挤成三行。 */
  .items {
    grid-template-columns: minmax(0, 1fr);
  }
  .panel {
    flex: 1;
  }
  .diag-log {
    min-height: 240px;
  }
  .path-row {
    flex-wrap: wrap;
  }
}

/* -------------------------------------------------- 响应式：大屏
   大屏那条断点（≥1800px 时面板 940→1420、两列→三列）随 P10 一起退场：
   面板已经铺满、`.items` 也是 auto-fill —— 列数由宽度自己长出来，
   再写一遍断点就是第二份事实，两边迟早对不上。 */
@media (max-width: 720px) {
  .page {
    padding: 18px 16px 22px;
  }
  .body {
    flex-direction: column;
  }
  .rail {
    width: 100%;
    max-height: 180px;
  }
  .panel {
    width: 100%;
    max-height: none;
  }
  .item {
    align-items: flex-start;
    flex-direction: column;
    gap: 10px;
  }
  .item.wide .item-text {
    max-width: none;
  }
  .item.wide .item-control {
    width: 100%;
  }
  .ctl-text {
    flex: 1;
    width: auto;
  }
  .ctl-select {
    width: 100%;
  }
  .panel.is-log .panel-head,
  .panel.is-diag .panel-head {
    padding: 16px 16px 12px;
  }
  .diag-top {
    padding: 10px 16px;
  }
  .stat-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }
  .panel.is-log .log-rack .item {
    padding: 12px 16px;
  }
  .panel.is-log .rack-foot {
    padding: 12px 16px;
  }
  .logsec-head {
    padding: 11px 16px 9px;
  }
  .item-control .dir-row .ctl-text {
    flex: 1;
    width: auto;
  }
  .themepick {
    width: 100%;
  }
  .tcard {
    flex: 1;
    width: auto;
  }
}
</style>
