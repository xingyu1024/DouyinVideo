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
  action: "",
  title: "",
  percent: 0,
  bytesPerSecond: 0,
  transferred: 0,
  total: 0,
};

/**
 * 更新类 IPC 都长一个样：调一个通道、拿回一份完整快照、出错就退回一份带话的快照。
 * 抽出来是为了让新增通道不必再抄一遍 try/catch —— 漏一个 catch，异常就会直接
 * 冒到 Vue 的事件处理里变成未捕获错误。
 */
async function invokeUpdate(method, failMessage) {
  const api = window.desktopAPI;
  if (typeof api?.[method] !== "function") return { ...NO_UPDATE_API };
  try {
    return (await api[method]()) || { ...NO_UPDATE_API };
  } catch {
    return { ...NO_UPDATE_API, state: "error", message: failMessage };
  }
}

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
export function checkUpdate() {
  return invokeUpdate("checkUpdate", "检查更新失败，请稍后重试或查看日志。");
}

/** 用户点了「立即更新」：开始下载。只有安装版会真的动起来。 */
export function downloadUpdate() {
  return invokeUpdate("downloadUpdate", "开始下载失败，请稍后重试或查看日志。");
}

/** 中止下载。状态由主进程推回来的 update-cancelled 决定，这里只负责发指令。 */
export function cancelUpdate() {
  return invokeUpdate("cancelUpdate", "取消下载失败，请稍后重试或查看日志。");
}

/** 装已下好的更新：主进程会先收干净内核再退出安装，这个 Promise 通常不会回来。 */
export function installUpdate() {
  return invokeUpdate("installUpdate", "重启安装失败，请稍后重试或查看日志。");
}

/**
 * 订阅主进程推来的更新状态。
 *
 * 为什么要推送而不是继续轮询：下载进度一秒能变几十次，2 秒一轮的 IPC 拉取
 * 画出来的进度条是一格一格跳的，而且设置页不在前台时那份轮询纯属白跑。
 *
 * @returns {function} 退订函数；纯浏览器调试时返回空函数，调用方不必判空。
 */
export function onUpdateEvent(handler) {
  const api = window.desktopAPI;
  if (typeof api?.onUpdateEvent !== "function") return () => {};
  try {
    const off = api.onUpdateEvent((snapshot) => {
      if (snapshot) handler({ ...NO_UPDATE_API, ...snapshot });
    });
    return typeof off === "function" ? off : () => {};
  } catch {
    return () => {};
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

/** 空读数：纯浏览器调试、或老外壳没有这条通道时用它，界面照常渲染（显示「—」）。 */
export const NO_METRICS = { ok: false, processes: [], total: 0, at: "" };

/**
 * 读一次进程内存（主进程 / 界面 / GPU / 辅助进程的工作集与峰值）。
 *
 * `app.getAppMetrics()` 只在主进程拿得到 —— 内核看不见渲染进程与 GPU 的账，
 * 所以这条读数只能走外壳桥（T12）。降级口径与其它桌面能力一致：拿不到就给空读数，
 * 不抛异常（否则会冒进 Vue 的定时器回调里变成未捕获错误）。
 */
export async function appMetrics() {
  const api = window.desktopAPI;
  if (typeof api?.metrics !== "function") return { ...NO_METRICS };
  try {
    return (await api.metrics()) || { ...NO_METRICS };
  } catch {
    return { ...NO_METRICS };
  }
}
