/**
 * Electron 内嵌浏览器与 Python 内核之间的 cookie 桥。
 *
 * 登录态的真正持有者是 Electron 的 persist:douyin 分区，内核通过 Playwright
 * 接管看不到、也写不进这个分区；因此由外壳负责双向同步。
 */

const LOGIN_COOKIE_NAMES = new Set([
  "sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt",
]);
const COOKIE_PUSH_DELAY = 1500;
const COOKIE_PUSH_INTERVAL = 30000;
const COOKIE_DOMAINS = ["douyin.com", "iesdouyin.com"];

function isAllowedCookieDomain(domain) {
  const host = String(domain || "").toLowerCase().replace(/^\./, "").replace(/\.$/, "");
  return COOKIE_DOMAINS.some((item) => host === item || host.endsWith(`.${item}`));
}

function toKernelCookie(cookie) {
  const sameSite = {
    no_restriction: "None",
    lax: "Lax",
    strict: "Strict",
  }[cookie.sameSite];
  return {
    name: cookie.name,
    value: cookie.value,
    domain: cookie.domain || ".douyin.com",
    path: cookie.path || "/",
    expires: typeof cookie.expirationDate === "number" ? cookie.expirationDate : -1,
    httpOnly: Boolean(cookie.httpOnly),
    secure: Boolean(cookie.secure),
    ...(sameSite ? { sameSite } : {}),
  };
}

function toElectronCookie(cookie) {
  const domain = cookie.domain || ".douyin.com";
  const path = cookie.path || "/";
  const host = domain.replace(/^\./, "");
  const item = {
    url: `https://${host}${path}`,
    domain,
    path,
    name: cookie.name,
    value: cookie.value || "",
    secure: Boolean(cookie.secure),
    httpOnly: Boolean(cookie.httpOnly),
  };
  if (typeof cookie.expires === "number" && cookie.expires > 0) {
    item.expirationDate = cookie.expires;
  }
  return item;
}

function signatureOf(cookies) {
  return cookies
    .map((c) => `${c.name}=${c.value}`)
    .sort()
    .join("&");
}

function createCookieBridge({ getView, kernelApi, log }) {
  let cookieTimer = null;
  let cookieTicker = null;
  let cookieSignature = "";

  async function pushCookies(reason) {
    const view = getView();
    if (!view) return;
    let list = [];
    try {
      list = await view.webContents.session.cookies.get({});
    } catch (error) {
      log("读取浏览器 cookie 失败：", error?.message || error);
      return;
    }
    const cookies = list
      .filter((c) => c && c.name && isAllowedCookieDomain(c.domain))
      .map(toKernelCookie);
    const signature = signatureOf(cookies);
    if (signature === cookieSignature) return;
    const result = await kernelApi("/api/cookies/import", {
      method: "POST",
      body: JSON.stringify({ cookies, reason }),
    });
    if (!result) {
      log("内核还没就绪，这次 cookie 同步没有落地（等下一次触发）");
      return;
    }
    if (!result.ok) {
      log("同步 cookie 到内核失败：", result.error || "");
      return;
    }
    cookieSignature = signature;
  }

  function schedulePush(reason) {
    if (cookieTimer) return;
    cookieTimer = setTimeout(() => {
      cookieTimer = null;
      pushCookies(reason);
    }, COOKIE_PUSH_DELAY);
  }

  async function pullCookies() {
    const view = getView();
    if (!view) return;
    const data = await kernelApi("/api/cookies/export");
    const list = (Array.isArray(data?.cookies) ? data.cookies : [])
      .filter((item) => item && isAllowedCookieDomain(item.domain));
    if (!list.length) return;
    const session = view.webContents.session;
    const existing = await session.cookies.get({});
    if (existing.some((c) => LOGIN_COOKIE_NAMES.has(c.name)
      && isAllowedCookieDomain(c.domain))) return;
    let done = 0;
    for (const item of list) {
      try {
        await session.cookies.set(toElectronCookie(item));
        done += 1;
      } catch {
        /* 单条过期或格式不合法，跳过即可 */
      }
    }
    if (done) log(`已从配置库往浏览器注入 ${done} 条 cookie（浏览器里没有登录态）`);
  }

  function setupCookieBridge(view) {
    const session = view.webContents.session;
    session.cookies.on("changed", () => schedulePush("changed"));
    cookieTicker = setInterval(() => pushCookies("timer"), COOKIE_PUSH_INTERVAL);
    pullCookies().then(() => pushCookies("startup")).catch(() => {});
  }

  function stopCookieBridge() {
    if (cookieTimer) clearTimeout(cookieTimer);
    if (cookieTicker) clearInterval(cookieTicker);
    cookieTimer = cookieTicker = null;
  }

  function resetSignature() {
    cookieSignature = "";
  }

  return { setupCookieBridge, stopCookieBridge, pushCookies, resetSignature };
}

module.exports = {
  LOGIN_COOKIE_NAMES,
  COOKIE_PUSH_DELAY,
  COOKIE_PUSH_INTERVAL,
  COOKIE_DOMAINS,
  isAllowedCookieDomain,
  toKernelCookie,
  toElectronCookie,
  signatureOf,
  createCookieBridge,
};
