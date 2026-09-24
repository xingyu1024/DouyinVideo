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
  const response = await fetch(`${conn.value.base}${path}`, {
    method,
    headers,
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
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
