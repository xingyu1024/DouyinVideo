/**
 * 会话 store：连接内核、健康状态、系统信息、主题偏好。
 *
 * 桌面模式下地址与令牌由 Electron 预加载脚本注入；直接用浏览器打开界面时
 * 退回默认端口，方便单独调样式（此时没有内嵌浏览器与窗口按钮）。
 */

import { markRaw, reactive, watch } from "vue";
import { applyTokens } from "../theme/apply";
import { initMotion } from "../theme/motion";
import { conn, get, post } from "./http";
import { notify } from "./ui";
import {
  data,
  refreshRecords,
  refreshRuns,
} from "./data";
import {
  bindEvents, bindReconnect, bindSession, browser, resetReconnect, startTicker, task,
} from "./task";

const THEME_KEY = "dy.ui.theme";
const DENSITY_KEY = "dy.ui.density";

export const session = reactive({
  connected: false,
  connecting: true,
  health: {},
  system: {
    version: "", port: 0, db: "", schema: "", save_dir: "", log_dir: "",
    records: 0, runs: 0, authors: 0, list: 0, cookies: 0, uptime: 0,
  },
  theme: "dark",
  density: "compact",
});

// task.js 需要读写连接状态，但两个 store 不能互相 import（会成环），
// 所以在模块初始化时把引用交过去。
bindSession(session);

/**
 * 「已登录但没有账号头像」时向内核要一次账号信息。
 *
 * 为什么由界面发起：内核那边只在被问的时候才去敲抖音（`/api/account/refresh`）。
 * 埋在 health 里最省事，但那是每 3 秒一次的轮询，等于没人让它联网它自己联网。
 * 一次会话只问一次（`profileAsked`）：内核读不到时会写日志而不是给图，
 * 反复追问只会把外网请求变成骚扰；登出再登录会把这个闸门放回去。
 */
let profileAsked = false;
watch(
  () => [Boolean(session.health.logged_in), session.health.account?.avatar_url || ""],
  ([on, avatar]) => {
    if (!on) { profileAsked = false; return; }
    if (profileAsked || avatar) return;
    profileAsked = true;
    post("/api/account/refresh").catch(() => {});
  },
  { immediate: true },
);

/**
 * SSE 断线重连时由 task.js 调用：重新问一次内核地址再探活。
 *
 * 只重建 EventSource 是不够的 —— 内核重启后端口会变（源码态每次随机），
 * 拿着旧 base 重连等于永远连不上。这里顺着 `connect()` 的同一条路把地址
 * 从外壳再要一次。
 */
bindReconnect(async () => {
  if (window.desktopAPI) {
    const info = await window.desktopAPI.info();
    conn.value = {
      base: info.apiBase,
      token: info.token,
      cdpPort: info.cdpPort,
      projectRoot: info.projectRoot,
    };
  }
  await refreshHealth();
});

/**
 * 桌面壳里偏好存在数据根的 ui-prefs.json（界面从随机端口加载，localStorage
 * 会按端口分档，重启就丢）；浏览器调试态退回 localStorage。
 */
function readDesktopPrefs() {
  try {
    if (window.desktopAPI && typeof window.desktopAPI.getUiPrefs === "function") {
      const prefs = window.desktopAPI.getUiPrefs();
      return prefs && typeof prefs === "object" ? prefs : {};
    }
  } catch {
    /* 桥没就绪时退回 localStorage */
  }
  return null;
}

function writePreference(prefKey, storageKey, value) {
  try {
    if (window.desktopAPI && typeof window.desktopAPI.setUiPrefs === "function") {
      window.desktopAPI.setUiPrefs({ [prefKey]: value });
    }
  } catch {
    /* 写文件失败只影响"下次记住"，不影响本次 */
  }
  try {
    localStorage.setItem(storageKey, value);
  } catch {
    /* 隐私模式下写不进去，只影响"下次记住"，不影响本次 */
  }
}

export function readStoredTheme() {
  const prefs = readDesktopPrefs();
  if (prefs && (prefs.theme === "light" || prefs.theme === "dark")) return prefs.theme;
  try {
    return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

/** 密度只有两档，读错一律回紧凑（默认档也是令牌与 Naive 两侧的默认值）。 */
export function readStoredDensity() {
  const prefs = readDesktopPrefs();
  if (prefs && (prefs.density === "comfortable" || prefs.density === "compact")) {
    return prefs.density;
  }
  try {
    return localStorage.getItem(DENSITY_KEY) === "comfortable" ? "comfortable" : "compact";
  } catch {
    return "compact";
  }
}

/** 切换主题：写偏好 + 应用令牌 + 同步 Electron 窗口底色。 */
export function setTheme(mode) {
  session.theme = mode === "light" ? "light" : "dark";
  writePreference("theme", THEME_KEY, session.theme);
  applyTokens(session.theme, session.density);
  return session.theme;
}

/**
 * 切换密度：行高 / 控制高 / 面板内距 / 列间距四件事一起动。
 *
 * 必须同时喂给 `applyTokens`（自绘部分）和 `buildOverrides`（Naive 组件，见 App.vue）
 * —— 只动一边会得到"表格松了、卡片还紧"的半截密度，而这种错位在紧凑档下看不出来。
 */
export function setDensity(dens) {
  session.density = dens === "comfortable" ? "comfortable" : "compact";
  writePreference("density", DENSITY_KEY, session.density);
  applyTokens(session.theme, session.density);
  return session.density;
}

// 重连放弃后（task.js 的 RECONNECT_MAX_ATTEMPTS 到顶）给用户一条出路：
// 窗口重新聚焦时复位计数、立刻再试，不用重启界面。
if (typeof window !== "undefined") {
  window.addEventListener("focus", () => {
    resetReconnect();
  });
}

export function initTheme() {
  session.theme = readStoredTheme();
  session.density = readStoredDensity();
  initMotion();
  applyTokens(session.theme, session.density);
  return session.theme;
}

/** 首屏一次拿全，省得加载时抖动。 */
async function bootstrap() {
  const result = await get("/api/bootstrap");
  if (!result.health) return;
  session.health = result.health;
  session.system = result.system || session.system;
  data.settings = result.settings || data.settings;
  data.nameRule = result.name_rule || data.nameRule;
  data.list = result.list || data.list;
  data.authors = result.authors
    ? { ...result.authors, rows: markRaw(result.authors.rows || []) }
    : data.authors;
  data.modes = result.modes || data.modes;
  data.logLevels = result.log_levels || data.logLevels;
  if (result.task) {
    task.running = Boolean(result.task.running);
    if (result.task.label) task.label = result.task.label;
  }
  browser.attached = Boolean(result.health.attached);
  await Promise.all([refreshRecords(), refreshRuns()]);
}

export async function refreshHealth() {
  const result = await get("/api/health");
  if (result.ok !== undefined) {
    session.health = result;
    browser.attached = Boolean(result.attached);
  }
  return result;
}

export async function connect() {
  session.connecting = true;
  try {
    if (window.desktopAPI) {
      const info = await window.desktopAPI.info();
      conn.value = {
        base: info.apiBase,
        token: info.token,
        cdpPort: info.cdpPort,
        projectRoot: info.projectRoot,
      };
    } else {
      conn.value = { ...conn.value, base: "http://127.0.0.1:8765" };
    }
  } catch {
    conn.value = { ...conn.value, base: "http://127.0.0.1:8765" };
  }

  try {
    await refreshHealth();
    session.connected = true;
    await bootstrap();
  } catch (error) {
    session.connected = false;
    notify(false, "未连接到内核", String(error).slice(0, 120));
  } finally {
    session.connecting = false;
  }

  // 手动重连是新的一轮：历史计数（可能已在放弃上限）不清的话，
  // 内核明明回来了 EventSource 却被上限挡住不再重试。
  resetReconnect();
  bindEvents();
  startTicker();
}

export const hasDesktop = Boolean(window.desktopAPI);
