/**
 * HTTP 通道：控制面（启动任务、改配置、改清单、查数据）。
 *
 * 与 SSE 的分工是固定的：需要「回应」的走 HTTP，只需要「推送」的走 SSE。
 * 两条通道共用这里的 base 与 token，避免各模块各持一份配置。
 */

import { ref } from "vue";

/** 连接信息。由 session.connect() 填入（桌面模式下来自 Electron 预加载脚本）。 */
export const conn = ref({ base: "", token: "", cdpPort: 0, projectRoot: "" });

export async function request(method, path, payload) {
  const headers = { "Content-Type": "application/json" };
  if (conn.value.token) headers["X-Auth-Token"] = conn.value.token;
  let response;
  try {
    response = await fetch(`${conn.value.base}${path}`, {
      method,
      headers,
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
  } catch (err) {
    // 内核没起来 / 中途退出 / 网络断了时 fetch 会直接 reject。不接住的话，
    // 调用方（onMounted 里的 refreshX、SSE 回调里的刷新）就是一条 unhandled
    // rejection：界面留着旧数据，也不告诉用户出了什么事。
    return { ok: false, error: `连不上内核（${err?.message || err}）` };
  }
  let data = {};
  try {
    data = await response.json();
  } catch {
    /* 空响应体按成功处理 */
  }
  if (!response.ok && !data.error) data.error = `HTTP ${response.status}`;
  return data;
}

export const get = (path) => request("GET", path);
export const post = (path, payload = {}) => request("POST", path, payload);
export const del = (path) => request("DELETE", path);

/**
 * 一条下载记录的媒体地址 —— 预览弹窗与首页封面横带共用，拼 URL 只许这一处。
 *
 * 放在 HTTP 层而不是 `utils/media.js`：类型表那边不许 import 任何东西，
 * `tests/test_preview.py` 要用裸 node 把那张表跑一遍（Vite 的解析器不在场），
 * 表文件里多一条 `import` 就会红。而这三条事实本来就全是传输层的事：
 *   1. 必须走内核的 `/api/media`，不能给 `file://`：界面本身是 http 页面
 *      （webSecurity 开着），Chromium 会拒绝加载本地文件；
 *   2. token 只能进查询串，`<img>` / `<video>` 的 src 带不了自定义 header；
 *   3. 没有文件路径或还没连上就是空串，调用方据此不发病急请求（404 只会在
 *      控制台留一行，界面上那一格空着，看不出是文件被搬走了还是坏了）。
 */
export function mediaSrc(row) {
  const p = row?.file_path;
  if (!p || !conn.value.base) return "";
  const query = new URLSearchParams({ path: String(p), token: conn.value.token || "" });
  return `${conn.value.base}/api/media?${query}`;
}
