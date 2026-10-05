/**
 * 桌面能力（Electron 外壳独有的那部分）。
 *
 * 界面在纯浏览器里也能打开调试，所以每个函数都必须安全降级，
 * 不能因为 desktopAPI 不存在就抛异常。
 */

export const inDesktop = Boolean(window.desktopAPI);

const NO_UPDATE_API = {
  ok: false,
  mode: "off",
  source: "browser",
  version: "",
  latestVersion: "",
  state: "unavailable",
  message: "浏览器调试模式没有桌面更新能力，请使用安装版或 portable 版。",
  hint: "",
};

/** 读取桌面更新状态。纯浏览器调试时返回稳定的空快照。 */
export async function updateInfo() {
  const api = window.desktopAPI;
  if (!api?.updateInfo) return { ...NO_UPDATE_API };
  try {
    return (await api.updateInfo()) || { ...NO_UPDATE_API };
  } catch {
    return {
      ...NO_UPDATE_API,
      message: "读取更新状态失败，请查看日志。",
    };
  }
}

/** 手动检查更新。错误只返回状态，不把异常抛给视图。 */
export async function checkUpdate() {
  const api = window.desktopAPI;
  if (!api?.checkUpdate) return { ...NO_UPDATE_API };
  try {
    return (await api.checkUpdate()) || { ...NO_UPDATE_API };
  } catch {
    return {
      ...NO_UPDATE_API,
      state: "error",
      message: "检查更新失败，请稍后重试或查看日志。",
    };
  }
}

/** 挑目录。返回空串表示用户取消了。 */
export async function pickDirectory() {
  const api = window.desktopAPI;
  if (!api?.pickDirectory) return "";
  try {
    return (await api.pickDirectory()) || "";
  } catch {
    return "";
  }
}

/** 复制到剪贴板。返回是否成功，由调用方决定怎么提示。 */
export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(String(text ?? ""));
    return true;
  } catch {
    return false;
  }
}

/**
 * 清空内嵌浏览器的持久化登录态。
 *
 * 内核只能清掉配置库和它自己持有的浏览器上下文；真正的登录态存在 Electron 的
 * persist:douyin session 里，必须由外壳清。纯浏览器调试时没有这一步，安全跳过。
 */
export async function clearBrowserCookies() {
  const api = window.desktopAPI;
  if (!api?.clearBrowserCookies) return true;
  try {
    const result = await api.clearBrowserCookies();
    return result?.ok !== false;
  } catch {
    return false;
  }
}
