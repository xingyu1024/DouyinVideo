/**
 * 外部协议守卫（单独成模块，便于被测试直接引用）。
 *
 * 背景：抖音网页会主动尝试唤起手机 App —— 页面里有 `douyin://`、
 * `snssdk1128://`、`bytedance://` 这类自定义协议的跳转。Chromium 对**未注册**的
 * 自定义协议不自己处理，而是交给操作系统去「找能打开它的应用」；Windows 上找不到
 * 关联程序，就会弹出「你需要新的应用来打开此链接」并把用户送去 Microsoft Store。
 *
 * 表现：一接管浏览器（视图从本地占位页切到真实抖音页面）就弹商店，
 * 看着像程序出故障，其实跟程序无关。拦在这里比去改系统设置干净。
 *
 * 这里**只**放行常规 Web 协议，其余一律不交给系统；http/https 仍按原样放行，
 * 所以不影响正常使用。
 *
 * 白名单刻意不含 `data:` 与 `blob:`：本项目没有任何一处靠它们做**导航**
 * （界面走内核的 http，占位页也是 http），而 `data:` 顶层导航是现成的钓鱼手法
 * —— 远程页面能把顶层框架换成一段自造的 HTML，地址栏还停在原处。
 * `file:` / `chrome:` / `devtools:` 保留：前者是"直接打开 dist/index.html"
 * 那种用法要用的，后两者是 DevTools 自己的窗口，与本应用的页面无关。
 */

const { shell } = require("electron");

const ALLOWED_SCHEMES = new Set([
  "http:", "https:", "about:", "file:", "chrome:", "devtools:",
]);

/** URL 是否属于允许在窗口内导航的协议。解析失败一律视为不允许。 */
function isAllowedUrl(url) {
  try {
    return ALLOWED_SCHEMES.has(new URL(url).protocol);
  } catch {
    // javascript:、空的、畸形的都归到这里
    return false;
  }
}

/**
 * 给一个 webContents 装上协议白名单。
 *
 * @param {object} contents Electron 的 webContents（BrowserWindow 或 WebContentsView）
 * @param {object} [options]
 * @param {string} [options.label] 日志前缀
 * @param {(url: string, kind: string) => void} [options.onBlocked] 拦截回调
 * @param {(url: string) => void} [options.onExternal] http(s) 新窗口交给系统浏览器时回调
 * @returns {{ blocked: () => number }} 拦截计数（测试用）
 */
function guardWebContents(contents, options = {}) {
  const label = options.label || "webContents";
  const onBlocked = options.onBlocked || (() => {});
  const onExternal = options.onExternal || (() => {});
  // 同一个协议会被页面反复尝试：实测一次会话里 bytedance://dispatch_message/
  // 被拉起上百次，逐条记日志会把真正的下载进度完全淹没（2026-09-24 真机）。
  // 于是按协议节流——首次记一条，之后每满 100 条补一条带累计数的。
  const REPORT_EVERY = 100;
  const hits = new Map();
  let blocked = 0;

  const report = (url, kind) => {
    let scheme = "";
    try {
      scheme = new URL(url).protocol;
    } catch {
      scheme = (String(url).split(":")[0] || "?") + ":";
    }
    const times = (hits.get(scheme) || 0) + 1;
    hits.set(scheme, times);
    if (times === 1 || times % REPORT_EVERY === 0) {
      try {
        onBlocked(String(url || ""), kind, { scheme, times });
      } catch {
        /* 回调本身出错不应该影响拦截 */
      }
    }
  };

  const block = (event, url, kind) => {
    if (isAllowedUrl(url)) return false;
    blocked += 1;
    report(url, kind);
    if (event && typeof event.preventDefault === "function") event.preventDefault();
    return true;
  };

  // 顶层导航与重定向
  contents.on("will-navigate", (event, url) => block(event, url, "navigate"));
  contents.on("will-redirect", (event, url) => block(event, url, "redirect"));
  // 子框架（分享面板、广告 iframe）同样会拉起 App
  contents.on("will-frame-navigate", (event, url) =>
    block(event, url || (event && event.url) || "", "frame")
  );

  // window.open / target=_blank：http(s) 交给系统浏览器，其余拒绝
  contents.setWindowOpenHandler(({ url }) => {
    if (isAllowedUrl(url) && /^https?:/i.test(url)) {
      try {
        onExternal(String(url));
      } catch {
        /* 忽略 */
      }
      shell.openExternal(url).catch(() => {});
    } else {
      blocked += 1;
      report(url, "popup");
    }
    return { action: "deny" };
  });

  return { blocked: () => blocked, label };
}

module.exports = { ALLOWED_SCHEMES, isAllowedUrl, guardWebContents };
