/**
 * 会话 store：连接内核、健康状态、系统信息、主题偏好。
 *
 * 桌面模式下地址与令牌由 Electron 预加载脚本注入；直接用浏览器打开界面时
 * 退回默认端口，方便单独调样式（此时没有内嵌浏览器与窗口按钮）。
 */

import { reactive } from "vue";
import { applyTokens } from "../theme/apply";
import { conn, get } from "./http";
import { notify } from "./ui";
import {
  data,
  refreshRecords,
  refreshRuns,
} from "./data";
import { bindEvents, bindSession, browser, startTicker, task } from "./task";

const THEME_KEY = "dy.ui.theme";

export const session = reactive({
  connected: false,
  connecting: true,
  health: {},
  system: {
    version: "", port: 0, db: "", schema: "", save_dir: "", log_dir: "",
    records: 0, runs: 0, authors: 0, list: 0, cookies: 0, uptime: 0,
  },
  theme: "dark",
});

// task.js 需要读写连接状态，但两个 store 不能互相 import（会成环），
// 所以在模块初始化时把引用交过去。
bindSession(session);

export function readStoredTheme() {
  try {
    return localStorage.getItem(THEME_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

/** 切换主题：写偏好 + 应用令牌 + 同步 Electron 窗口底色。 */
export function setTheme(mode) {
  session.theme = mode === "light" ? "light" : "dark";
  try {
    localStorage.setItem(THEME_KEY, session.theme);
  } catch {
    /* 隐私模式下写不进去，只影响"下次记住"，不影响本次 */
  }
  applyTokens(session.theme);
  return session.theme;
}

export function initTheme() {
  session.theme = readStoredTheme();
  applyTokens(session.theme);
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
  data.authors = result.authors || data.authors;
  data.modes = result.modes || data.modes;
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

  bindEvents();
  startTicker();
}

export const hasDesktop = Boolean(window.desktopAPI);
