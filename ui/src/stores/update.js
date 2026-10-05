/**
 * 更新状态：全应用唯一一份，设置页与更新弹框都读它。
 *
 * 为什么要有这个 store：更新这件事有两个消费方 —— 设置页那块「软件更新」面板，
 * 和挂在 AppShell 上的更新弹框。以前状态只活在 SettingsView 里，而且还被
 * `active === "diagnostics"` 挡着：不在诊断页就不刷新。结果就是
 * ① 弹框拿不到进度；② 后台自动检查发现的新版没人知道。
 *
 * 数据来路有两条，都是主进程给的同一份快照：
 *   - `updateInfo()` 拉一次（进界面时对齐用）；
 *   - `onUpdateEvent()` 推（下载进度一秒能变几十次，轮询画出来是一格一格跳的）。
 */
import { computed, reactive, ref } from "vue";
import {
  cancelUpdate,
  checkUpdate,
  downloadUpdate,
  installUpdate,
  onUpdateEvent,
  updateInfo,
} from "../utils/desktop";

const EMPTY = {
  ok: true,
  mode: "off",
  source: "dev",
  version: "",
  latestVersion: "",
  state: "off",
  message: "",
  hint: "",
  action: "",
  title: "",
  percent: 0,
  bytesPerSecond: 0,
  transferred: 0,
  total: 0,
};

export const update = reactive({ ...EMPTY });

/** 「检查更新」按钮的转圈。只跟手动检查走，自动检查不该让按钮转。 */
export const checking = ref(false);
/** 下载/取消/重启的指令在飞，用来禁掉按钮，避免连点点出两次下载。 */
export const acting = ref(false);
/** 界面自己的更新弹框开没开。 */
export const dialogOpen = ref(false);

/** 手动检查中：这一轮的结局要直接弹框给人看，而不是只点一个小红点。 */
let manual = false;
let unsubscribe = null;

function num(value) {
  const n = Number(value);
  return Number.isFinite(n) ? n : 0;
}

export function normalizeUpdate(snapshot = {}) {
  return {
    ok: snapshot.ok !== false,
    mode: String(snapshot.mode || "off"),
    source: String(snapshot.source || "dev"),
    version: String(snapshot.version || ""),
    latestVersion: String(snapshot.latestVersion || ""),
    state: String(snapshot.state || "idle"),
    message: String(snapshot.message || ""),
    hint: String(snapshot.hint || ""),
    action: String(snapshot.action || ""),
    title: String(snapshot.title || ""),
    percent: Math.max(0, Math.min(100, Math.round(num(snapshot.percent)))),
    bytesPerSecond: num(snapshot.bytesPerSecond),
    transferred: num(snapshot.transferred),
    total: num(snapshot.total),
  };
}

function apply(snapshot) {
  Object.assign(update, normalizeUpdate(snapshot));
  // 手动检查的结局要摆在人面前；后台自动检查只点侧栏那个小红点，
  // 正在下载的时候突然弹一个框会把人吓一跳。
  if (manual && ["available", "downloaded", "error", "latest"].includes(update.state)) {
    dialogOpen.value = true;
  }
}

/**
 * 有没有"需要用户看一眼"的更新。侧栏那颗灯就认这个。
 * 下载中也算：弹框收起来之后，这颗灯是唯一的回路。
 */
export const hasNews = computed(
  () => ["available", "downloaded", "downloading"].includes(update.state)
);

/**
 * 能不能发起一次检查。
 *
 * 下载中要禁掉：检查会把状态压成 checking，而进度事件是"合并进上一个状态"的，
 * 于是版本号、标题这些字段会被那次检查冲成空白 —— 下载还在跑，弹框上的说明
 * 却没了。想重新检查，先取消下载。
 */
export const canCheck = computed(() => (
  !checking.value
  && ["installed", "notify"].includes(update.mode)
  && !["off", "unavailable", "checking", "downloading"].includes(update.state)
));

/**
 * 只有安装版能就地下载并重启，另两种形态给的是"自己去下新包"的提示。
 * 还要卡在 available 这一步：下载中 action 仍是 confirm（主进程为了不冲掉
 * 弹框上的版本号会沿用上一次的字段），少了这个条件就会一边转进度一边还挂着
 * 一个「立即更新」按钮。
 */
export const canDownload = computed(() => (
  update.mode === "installed" && update.action === "confirm" && update.state === "available"
));

export const downloading = computed(() => update.state === "downloading");
export const ready = computed(() => update.state === "downloaded");

/** 一行给人看的进度，例如「42% · 3.1 MB/s」。没有速度就只给百分比。 */
export const progressText = computed(() => {
  if (!downloading.value) return "";
  const speed = update.bytesPerSecond;
  if (!speed) return `${update.percent}%`;
  const mb = speed / 1048576;
  return mb >= 1
    ? `${update.percent}% · ${mb.toFixed(1)} MB/s`
    : `${update.percent}% · ${(speed / 1024).toFixed(0)} KB/s`;
});

/** 订阅主进程推送。重复调用不会叠监听。 */
export function initUpdateChannel() {
  if (unsubscribe) return unsubscribe;
  unsubscribe = onUpdateEvent(apply);
  updateInfo().then(apply).catch(() => {});
  return unsubscribe;
}

export function closeUpdateDialog() {
  dialogOpen.value = false;
}

/** 手动检查更新：弹框直接开起来，检查过程也在里面转。 */
export async function runUpdateCheck() {
  if (checking.value) return;
  checking.value = true;
  manual = true;
  dialogOpen.value = true;
  Object.assign(update, { state: "checking", message: "正在检查更新…" });
  try {
    apply(await checkUpdate());
  } finally {
    checking.value = false;
    manual = false;
  }
}

export async function startUpdate() {
  if (acting.value || !canDownload.value) return;
  acting.value = true;
  try {
    apply(await downloadUpdate());
  } finally {
    acting.value = false;
  }
}

export async function cancelUpdateDownload() {
  if (acting.value) return;
  acting.value = true;
  try {
    apply(await cancelUpdate());
  } finally {
    acting.value = false;
  }
}

/** 重启安装。主进程会先收干净内核，这个 Promise 大概率不会回来。 */
export async function installUpdateNow() {
  if (acting.value) return;
  acting.value = true;
  try {
    apply(await installUpdate());
  } finally {
    acting.value = false;
  }
}
