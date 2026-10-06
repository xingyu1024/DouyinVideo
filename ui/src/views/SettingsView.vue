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
 * 要吃掉剩余高度；其余分区按内容收（`docs/界面.md` §2 的既有约束）。
 */
import { computed, onMounted, onUnmounted, reactive, ref, watch } from "vue";
import { onBeforeRouteLeave } from "vue-router";
import { NButton, NInput, NInputNumber, NSwitch } from "naive-ui";
import AppIcon from "../components/AppIcon.vue";
import LogStream from "../components/LogStream.vue";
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
  update,
} from "../api";
import { pickDirectory, copyText } from "../utils/desktop";

const active = ref("");
const logLines = ref([]);
const currentLog = ref("");

function groupIcon(name) {
  if (name.includes("内容")) return "download";
  if (name.includes("采集")) return "filter";
  if (name.includes("并发")) return "server";
  if (name.includes("路径")) return "folder";
  if (name.includes("日志")) return "terminal";
  return "settings";
}

/**
 * 导航项。`data-test` 直接写死在按钮上：分组数由后端决定，
 * "第几项"这种定位方式会随配置变化而错位，所以锚点跟着分区的 key 走。
 * `rule` 标记这一项之前要断一道 —— 内核给的设置分组与界面自己的三项是两种东西。
 */
const navItems = computed(() => [
  ...data.settings.groups.map((group, index) => ({
    key: `group:${index}`,
    label: group.name,
    icon: groupIcon(group.name),
  })),
  { key: "naming", label: "文件名模板", icon: "docs", rule: true },
  { key: "appearance", label: "外观", icon: "theme" },
  { key: "diagnostics", label: "数据与诊断", icon: "bug" },
]);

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
  ["日志", "留多详细、留多久"],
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

/* —— 外观三档 ——
   这三项都是"点一下整屏就变了"的即时决定，与开关同一类，所以直接复用段控件
   （`.seg`：井底 + 选中那枚抬起来），不给它们输入框和保存按钮。
   主题与密度是令牌层的两个开关（theme/apply.js + theme/naive.js 两边同源），
   动效那一档落在 `html[data-motion]` 上，见 theme/motion.js。 */
const THEMES = [
  { value: "dark", label: "深色" },
  { value: "light", label: "浅色" },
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
      <h1 class="t-h2"><TextShimmer>设置</TextShimmer></h1>
      <span class="t-aux t-dim">开关改完立即生效；输入框改动点「保存」才写入配置库</span>
    </div>

    <div class="body">
      <nav class="rail" data-test="settings-menu">
        <template v-for="item in navItems" :key="item.key">
          <span v-if="item.rule" class="rail-rule" aria-hidden="true" />
          <button
            type="button" class="rail-item" :class="{ active: active === item.key }"
            :data-test="`nav-${item.key.replace(':', '-')}`"
            :aria-current="active === item.key ? 'true' : undefined"
            @click="active = item.key"
          >
            <span class="rail-ico"><AppIcon :name="item.icon" :size="15" /></span>
            <span class="clip">{{ item.label }}</span>
          </button>
        </template>
      </nav>

      <section class="panel" data-test="settings-panel"
               :class="{ flush: active === 'diagnostics' }">
        <GlowBorder :duration="18" :width="1" :opacity="0.2" />
        <div class="panel-head">
          <div class="panel-id">
            <span class="t-h3">{{ heading }}</span>
            <span v-if="panelSub" class="panel-sub">{{ panelSub }}</span>
          </div>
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
        <!-- 普通设置分组：机架单元。分组头横贯一条，下面是一行行参数 -->
        <div v-if="activeGroup" class="rack">
          <div class="rack-head">
            <AppIcon :name="groupIcon(activeGroup.name)" :size="14" />
            <span class="rack-line" aria-hidden="true" />
            <span class="rack-count">
              {{ activeGroup.items.length }} 项 ·
              {{ groupHasInputs ? "输入项要点保存" : "改完即时生效" }}
            </span>
          </div>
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
                    :value="Boolean(item.value)" size="small"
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
          <div class="rack-head">
            <AppIcon name="docs" :size="14" />
            <span class="rack-line" aria-hidden="true" />
            <span class="rack-count">
              {{ data.nameRule.items.length }} 项 · 输入项要点保存
            </span>
          </div>
          <div class="items">
            <div class="tip-box">
              模板里可用：<span class="mono">{{ data.nameRule.placeholders.join("  ") }}</span>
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
        </div>

        <!-- 外观：三项都是"点一下整屏就变"，与开关同一类，所以用段控件、不给保存 -->
        <div v-else-if="active === 'appearance'" class="rack">
          <div class="rack-head">
            <AppIcon name="theme" :size="14" />
            <span class="rack-line" aria-hidden="true" />
            <span class="rack-count">3 项 · 改完即时生效</span>
          </div>
          <div class="items">
            <div class="item">
              <div class="item-text">
                <span class="item-label">主题</span>
                <span class="item-hint">深色适合长时间使用，浅色适合白天或投屏</span>
              </div>
              <div class="seg" data-test="theme-seg" role="group" aria-label="主题">
                <button
                  v-for="opt in THEMES" :key="opt.value" type="button"
                  class="seg-item" :class="{ active: session.theme === opt.value }"
                  :data-theme="opt.value" :aria-pressed="session.theme === opt.value"
                  @click="setTheme(opt.value)"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>
            <div class="item">
              <div class="item-text">
                <span class="item-label">密度</span>
                <span class="item-hint">行高、控件高与面板内距一起变，表格与卡片同步</span>
              </div>
              <div class="seg" data-test="density-seg" role="group" aria-label="密度">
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
              <div class="seg" data-test="motion-seg" role="group" aria-label="动效">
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

        <!-- 下沿读数条：这个分区眼下的状态。
             面板通高、参数行按自身高度排，底下必然空出一截；这条钉在下沿，
             把那段空白交代成"机架的下半部分"，而不是一张没填满的卡。 -->
        <footer v-if="footStats.length" class="rack-foot" data-test="settings-readout">
          <span v-for="stat in footStats" :key="stat.k" class="rk">
            <i>{{ stat.k }}</i><b class="num">{{ stat.v }}</b>
          </span>
        </footer>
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
/* ------------------------------------------------------ 贴边导航列 */
/* 材质与外壳侧栏同一块：--bg-surface + 右侧发丝线 + 选中品牌浅底 + 品牌色文字。
   「贴边」是把 .page 的左 / 下内距用负外距退回去，让这一列直接接到内容区的边上。
   负值是照 .page 的 padding 写的，两处要一起改；不能多退，退过窗口沿就会让外壳
   那层 overflow:auto 冒出一条滚条。
   列本身 align-items: stretch（.body 的默认），面板也通高 —— 两栏站满、
   右侧留一条地，读起来是"外壳 + 工作面"。 */
.rail {
  display: flex;
  flex-direction: column;
  gap: var(--sp-xs);
  width: 188px;
  flex: none;
  min-height: 0;
  margin: 0 0 calc(-1 * var(--sp-xl)) calc(-1 * var(--sp-xl));
  padding: var(--sp-md) var(--sp-sm);
  background: var(--bg-surface);
  border-right: 1px solid var(--line);
  overflow-y: auto;
}
.rail-item {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-height: var(--ctl-h);
  padding: 0 var(--sp-sm);
  border: none;
  border-radius: var(--r-sm);
  background: transparent;
  color: var(--text-2);
  font-family: var(--font-family);
  font-size: var(--fs-body);
  line-height: var(--lh-body);
  text-align: left;
  cursor: pointer;
  transition: background var(--mo-fast) var(--ease), color var(--mo-fast) var(--ease);
}
.rail-item:hover {
  background: var(--bg-hover);
  color: var(--text-1);
}
.rail-item.active {
  background: var(--brand-soft);
  color: var(--brand-text);
}
.rail-item:focus-visible {
  outline: 2px solid var(--brand);
  outline-offset: -2px;
}
.rail-ico {
  flex: none;
  display: inline-flex;
}
/* 内核给的设置分组 ↔ 界面自己的三项：断一道，读起来是"两类东西"而不是一长串。
   只有发丝线、没有标题：分区名已经在按钮上了，再加一行小字就是抢注意力。 */
.rail-rule {
  flex: none;
  height: 1px;
  margin: var(--sp-sm) var(--sp-sm) var(--sp-xs);
  background: var(--line);
}
.panel {
  position: relative;
  flex: 1;
  min-width: 0;
  min-height: 0;
  max-width: 940px;
  display: flex;
  flex-direction: column;
  gap: var(--sp-md);
  padding: var(--sp-lg);
  border: 1px solid var(--line);
  border-radius: var(--r-lg);
  background: var(--bg-surface);
}
/*
  面板通高、宽度收 940：这两条都是把「一张卡片浮在空窗里」换成「两栏工作台」。
  宽度上限量的是阅读长度 —— 1148px 的面板里，一行开关的标签与开关之间能塞进
  一整段说明文字，「初始页面」那种输入框会被推到 1100px 之外去贴右边界。
  收到 940 后两列各约 430px，开关回到标签右手边，输入框也不再飘。
  高度不再跟内容走（P5 前是 `.panel.compact` 按内容收）：导航列本来就通高，
  面板收成一截的话，窗口下半部就是一整片空底；两栏都站满、右侧留一条地，
  读起来才是"外壳 + 工作面"，而不是"一张没填满的卡"。
  多出来的部分照旧由 .panel-body 自己滚，不会退回"整页滚动顶破边框"那版。
  「数据与诊断」例外（`.flush`）：那一档要读的是绝对路径与命令行，宽度是刚需，
  收到 940 会把 `D:\...\20261006_194225_ui.log` 从中间劈成两行。
*/
.panel.flush {
  max-width: none;
}
/* 内容区自己滚：标题与保存按钮固定，下面多长都不顶破面板 */
.panel-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow-y: auto;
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
  font-size: var(--fs-note);
  line-height: var(--lh-note);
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

/* ------------------------------------------------------ 参数行 */
/* 行间距交给每一行自己的下沿发丝线：两列的行必须**同一行高**，行与行之间再留
   一块 grid gap，那条线就断成两截、读不成"参数表"了。 */
.items {
  flex: none;
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  column-gap: var(--sp-lg);
  row-gap: 0;
  padding-bottom: var(--sp-xs);
}
.items > .tip-box,
.items > .band-note {
  grid-column: 1 / -1;
}
.item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-md);
  min-width: 0;
  /* 参数行不是卡片：没有底色、没有圆角，一行就是"一条发丝线隔开的参数"。
     六块灰色圆角砖一摆，"这一页有六张便签"的读法会盖过"这台机器有六项设置"；
     而机架面板上的参数本来就该是一条一条读下来的。 */
  padding: var(--sp-sm) var(--sp-xs);
  border-bottom: 1px solid var(--line);
  background: transparent;
  transition: background var(--mo-fast) var(--ease);
}
.item.wide {
  grid-column: 1 / -1;
}
/* 指针或键盘进了这一行：底色抬一档，说"改的是这儿" */
.item:hover {
  background: var(--bg-hover);
}
.item:focus-within {
  background: var(--bg-active);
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
  display: inline-flex;
  align-items: center;
  gap: var(--sp-sm);
  flex: none;
}
/* 跨满一行的输入项：控件那侧吃掉剩余宽度并把内容推到右端，
   否则一个 340px 的输入框会孤零零贴在说明文字旁边。 */
.item.wide .item-control {
  flex: 1;
  min-width: 0;
  justify-content: flex-end;
}
.ctl-num {
  width: 120px;
  flex: none;
}
.ctl-text {
  flex: 1;
  min-width: 0;
  max-width: 420px;
}
.dir-row {
  display: flex;
  align-items: center;
  gap: var(--sp-sm);
  min-width: 0;
  flex: 1;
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
  font-size: var(--fs-note);
  line-height: var(--lh-note);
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
@media (max-width: 820px) {  .body {
    flex-direction: column;
  }
  /* 堆叠后"贴左边"没有意义了，改成贴着上沿横着滚一排；
     负外距一并撤掉 —— 那组数值是按竖排的左 / 下内距算的。 */
  .rail {
    width: auto;
    flex: none;
    flex-direction: row;
    gap: var(--sp-sm);
    margin: 0 calc(-1 * var(--sp-xl)) 0 calc(-1 * var(--sp-xl));
    padding: var(--sp-sm) var(--sp-md);
    border-right: none;
    border-bottom: 1px solid var(--line);
    overflow-x: auto;
    overflow-y: visible;
  }
  .rail-item {
    flex: none;
  }
  /* 横排里那道分隔会变成一截断缝，读起来像"这儿缺了个按钮"，直接不要。 */
  .rail-rule {
    display: none;
  }
  /* 窄窗没有"另一半"可以并排，Bento 退回一列：开关与输入同样宽，
     两列排的话每格只剩 300px 出头，说明文字会挤成三行。 */
  .items {
    grid-template-columns: minmax(0, 1fr);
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

/* -------------------------------------------------- 响应式：大屏放宽
   940px 那条上限是**阅读长度**的约束（理由见 .panel 的说明），但到 1800px 以上的
   窗口上它就变成"左边一块、右边一大片空"：2560 的窗口里内容区 2496，面板只占
   940，剩下一千三百多像素全是空的。
   放宽的办法是**加一列**而不是把格子拉宽 —— 列数 2→3、面板 940→1420 之后，
   每格仍是 (1372 - 32) / 3 ≈ 446px，与 1440 窗口下那 447px 一模一样：
   读起来还是同一张表，只是大屏能横着多看一栏。
   写成断点而不是直接改成自适应，是为了让 1440 这个基准尺寸**一个像素都不动**
   （既有截图、docs/DESIGN.md 里那条 940 都仍然成立）。 */
@media (min-width: 1800px) {
  .panel {
    max-width: 1420px;
  }
  .items {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }
}
</style>
