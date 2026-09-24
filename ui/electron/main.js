/**
 * Electron 主进程：窗口外壳 + Python 内核的进程编排 + 内嵌浏览器视图。
 *
 * 职责边界刻意做得很窄：**这里没有任何业务逻辑**。
 * 采集、下载、配置读写全在 Python 内核里，Electron 只做三件事：
 *   1. 把内核拉起来，拿到它的端口；
 *   2. 提供窗口，并把界面需要的 API 地址 / 令牌注入给渲染进程；
 *   3. 提供一个可被 Playwright 接管的内嵌浏览器视图。
 *
 * 内嵌视图的两个开关缺一不可（POC 实测结论）：
 *   remote-debugging-port  暴露 DevTools 端点
 *   remote-allow-origins   Chromium 111+ 的 WebSocket 来源校验，不加连不上
 */

const electron = require("electron");

/**
 * 被当成纯 Node 跑时的兜底提示。
 *
 * 宿主环境里若带着 `ELECTRON_RUN_AS_NODE=1`，electron.cmd 会退化成普通 Node：
 * `require("electron")` 返回的不是模块而是可执行文件的路径字符串，解构出来的
 * `app` 是 undefined，报错停在 `app.on(...)` 上——一行 `TypeError: Cannot read
 * properties of undefined` 完全看不出原因，排查很费时间。这里就地拦下并说清楚。
 */
if (!electron || typeof electron !== "object" || !electron.app) {
  console.error(
    "\n[启动失败] Electron 被当成纯 Node 执行了。\n" +
    "  原因：环境变量 ELECTRON_RUN_AS_NODE 被设成了非空值\n" +
    "  （某些以 Electron 为外壳的 IDE / 终端会注入它）。\n\n" +
    "  解决：\n" +
    "    PowerShell  $Env:ELECTRON_RUN_AS_NODE = \"\"\n" +
    "    bash        unset ELECTRON_RUN_AS_NODE\n" +
    "  然后重新 yarn start。\n"
  );
  process.exit(1);
}

const { app, BrowserWindow, WebContentsView, ipcMain, dialog } = electron;
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const net = require("node:net");
const path = require("node:path");
const fs = require("node:fs");

const { guardWebContents } = require("./security");

// ---------------------------------------------------------------- 路径与工具

const here = __dirname;                                   // ui/electron
const uiRoot = path.resolve(here, "..");                  // ui/
const projectRoot = path.resolve(uiRoot, "..");           // 项目根

const DIST_DIR = path.join(uiRoot, "dist");
const DEV_URL = process.env.VITE_DEV_URL || "http://127.0.0.1:5173";
const DEV_MODE = process.env.DY_DEV === "1";

/**
 * 窗口底色。必须与 `ui/src/theme/tokens.js` 的 `themes.dark.bgBase` 一致 ——
 * 无边框窗口在缩放/最大化时会露出这层底色，两边不一致就会闪一下别的颜色。
 * 主进程是 CommonJS，import 不了 ESM 令牌，所以这里留一份，
 * 由 `tools/test_ui_style.py` 断言两处相等（改一处忘了另一处会红）。
 *
 * 下面内核启动失败页里的几个灰是例外：那是个独立的静态 HTML 字符串，
 * 不参与主题，也不该继承设计令牌，故不纳入守卫。
 */
const WINDOW_BG = "#101014";

let kernel = null;          // 子进程句柄
let browserView = null;     // 内嵌浏览器视图
let apiBase = "";
let viewVisible = true;

function log(...args) {
  const stamp = new Date().toTimeString().slice(0, 8);
  console.log(`[main ${stamp}]`, ...args);
}

/** 找 Python：优先项目虚拟环境，其次 PATH。 */
function findPython() {
  if (process.env.DY_PYTHON) return process.env.DY_PYTHON;
  const candidates = process.platform === "win32"
    ? [
        path.join(projectRoot, ".venv", "Scripts", "python.exe"),
        path.join(projectRoot, ".venv", "Scripts", "python"),
      ]
    : [
        path.join(projectRoot, ".venv", "bin", "python3"),
        path.join(projectRoot, ".venv", "bin", "python"),
      ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate)) return candidate;
  }

  // 回退到 PATH 上的 python。Windows 这里有个必须绕开的坑：
  // %LOCALAPPDATA%\Microsoft\WindowsApps 是「应用执行别名」目录，里面的
  // python.exe 只是个存根 —— 执行它不会启动解释器，而是打开 Microsoft Store
  // 让你去安装。表现为"程序一启动就弹商店"，且没有任何报错。
  const pathDirs = (process.env.PATH || "").split(path.delimiter).filter(Boolean);
  const names = process.platform === "win32"
    ? ["python.exe", "python3.exe"]
    : ["python3", "python"];
  for (const dir of pathDirs) {
    if (/[\\/]Microsoft[\\/]WindowsApps$/i.test(dir)) continue;  // 应用别名存根，跳过
    for (const name of names) {
      const full = path.join(dir, name);
      try {
        if (fs.statSync(full).isFile()) return full;
      } catch {
        /* 不存在或没权限，继续找下一个 */
      }
    }
  }

  throw new Error(
    "找不到可用的 Python 解释器。\n\n" +
    "请在项目根目录执行 python -m venv .venv 建立虚拟环境并安装依赖，" +
    "或设置环境变量 DY_PYTHON 指向 python.exe。"
  );
}

/** 向操作系统要一个空闲端口（给 CDP 用，避免写死端口撞车）。 */
function freePort() {
  return new Promise((resolve, reject) => {
    const server = net.createServer();
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const port = server.address().port;
      server.close(() => resolve(port));
    });
  });
}

// ---------------------------------------------------------------- 内核进程

/**
 * 启动 Python 内核，直到它打印 READY 行。
 * 约定：内核就绪后向 stdout 输出一行 `READY http://127.0.0.1:<port>`。
 */
function startKernel(cdpPort) {
  const python = findPython();
  const token = crypto.randomBytes(24).toString("hex");
  const args = [
    path.join(projectRoot, "app", "server.py"),
    "--port", "0",
    "--token", token,
    "--cdp-port", String(cdpPort),
  ];
  // 内核同时兼任静态资源服务器（dist）；开发模式下由 vite 提供界面，不必传
  if (!DEV_MODE && fs.existsSync(DIST_DIR)) {
    args.push("--static", DIST_DIR);
  }

  log("启动内核：", python, args.slice(1).join(" "));
  // 显式传递编码 + 清代理（bootstrap.py 会再兜底一次，这里双重保险）
  const spawnEnv = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" };
  for (const key of ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                     "http_proxy", "https_proxy", "all_proxy"]) {
    delete spawnEnv[key];
  }
  spawnEnv.NO_PROXY = "*";
  spawnEnv.no_proxy = "*";
  const child = spawn(python, args, {
    cwd: projectRoot,
    env: spawnEnv,
    stdio: ["ignore", "pipe", "pipe"],
    windowsHide: true,
  });
  kernel = child;

  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      reject(new Error("内核启动超时（15 秒），请检查 Python 环境与依赖是否完整"));
    }, 15000);

    child.stdout.on("data", (chunk) => {
      for (const line of String(chunk).split(/\r?\n/)) {
        const text = line.trim();
        if (!text) continue;
        log("内核>", text);
        const matched = text.match(/^READY\s+(http:\/\/\S+)$/);
        if (matched) {
          clearTimeout(timer);
          apiBase = matched[1];
          resolve({ apiBase, token });
        }
      }
    });

    child.stderr.on("data", (chunk) => {
      log("内核错误>", String(chunk).trim().slice(0, 500));
    });

    child.on("exit", (code, signal) => {
      clearTimeout(timer);
      if (code !== 0 && code !== null) {
        reject(new Error(`内核意外退出，代码 ${code}（${signal || "无信号"}）`));
      }
    });

    child.on("error", (error) => {
      clearTimeout(timer);
      reject(new Error(`无法启动内核：${error.message}`));
    });
  });
}

let kernelToken = "";

function stopKernel() {
  if (!kernel || kernel.killed) return;
  log("正在停止内核…");
  try {
    // 先礼貌地请求退出：让内核有机会收尾（关闭浏览器、写日志）
    fetch(`${apiBase}/api/system/shutdown`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Auth-Token": kernelToken },
    }).catch(() => {});
  } catch {
    /* 忽略：此时的目标只是尽力而为 */
  }
  setTimeout(() => {
    if (kernel && !kernel.killed) kernel.kill();
  }, 1200);
}

// ---------------------------------------------------------------- 外部协议守卫
//
// 具体实现见 ./security.js（单独成模块是为了能被测试直接引用）。
// 一句话：抖音页面会尝试唤起手机 App（douyin:// 等），Chromium 会把这交给系统，
// Windows 上找不到关联程序就弹 Microsoft Store。这里统一拦掉。

/** 把外壳侧的消息写进内核日志（内核未就绪时静默丢弃）。 */
function kernelNote(message, level = "info") {
  if (!apiBase || !kernelToken) return;
  fetch(`${apiBase}/api/system/note`, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-Auth-Token": kernelToken },
    body: JSON.stringify({ message, level }),
  }).catch(() => {});
}

// ---------------------------------------------------------------- 窗口与视图

function createMainWindow() {
  const win = new BrowserWindow({
    width: 1320,
    height: 880,
    minWidth: 900,
    minHeight: 700,
    // 与界面底色一致（WINDOW_BG）：最大化/还原的瞬间不会闪一下白底
    backgroundColor: WINDOW_BG,
    title: "抖音作品下载器",
    autoHideMenuBar: true,
    // 无边框 + 自绘标题栏。系统标题栏在深色界面里是一块突兀的浅色条，
    // 而且没法把状态胶囊、窗口按钮排成一体。
    frame: false,
    webPreferences: {
      preload: path.join(here, "preload.js"),
      contextIsolation: true,
      nodeIntegration: false,
      // 界面里的所有渲染都是 Vue 做的，禁止打开新窗口，避免变成"浏览器套浏览器"
      webSecurity: true,
      spellcheck: false,
    },
  });

  const url = DEV_MODE ? DEV_URL : `${apiBase}/`;
  log("加载界面：", url);
  win.loadURL(url);

  win.webContents.on("did-fail-load", (_event, code, desc) => {
    log("界面加载失败：", code, desc);
    if (!DEV_MODE) return;
    // 开发模式下 vite 还没起，给个明确提示而不是白屏
    win.loadURL(
      "data:text/html;charset=utf-8," +
        encodeURIComponent(
          `<body style="font:14px system-ui;padding:40px;background:#121212;color:#c9c9cf">
           <h2>界面尚未就绪</h2>
           <p>开发模式下需要先在 <code>ui/</code> 目录执行 <code>yarn dev:vite</code>，
           再启动本程序。</p><p style="color:#77777f">${DEV_URL}</p></body>`
        )
    );
  });

  return win;
}

/**
 * 内嵌浏览器视图。它不属于 Vue 的 DOM，而是叠在窗口上的一块原生区域，
 * 位置由渲染进程通过 IPC 上报（界面里放一个占位元素，把它 rect 传过来）。
 */
function createBrowserView(win, cdpPort) {
  const view = new WebContentsView({
    webPreferences: {
      nodeIntegration: false,
      contextIsolation: true,
      // 用独立的持久化 session：登录态能留到下次启动，不必每次扫码
      partition: "persist:douyin",
      webSecurity: true,
    },
  });
  view.setBackgroundColor(WINDOW_BG);
  win.contentView.addChildView(view);
  view.webContents.loadURL(`${apiBase}/__browser_view`);

  view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  browserView = view;
  log("浏览器视图就绪，CDP 端口：", cdpPort);
  return view;
}

function placeBrowserView(bounds) {
  if (!browserView) return;
  if (!bounds || bounds.width < 8 || bounds.height < 8 || !viewVisible) {
    // 收成 1×1 摆在窗口左上角，而不是 hide / 挪到窗口外。
    // 原因：被判定为"不可见"的页面，Chromium 会节流它的定时器、甚至不再派发
    // 交叉观察器回调，抖音的滚动懒加载就会卡在第一批数据上（表现为"采集不动了"）。
    // 留一个像素在窗口内，页面始终是可见状态，视觉上却等于不存在。
    browserView.setBounds({ x: 0, y: 0, width: 1, height: 1 });
    return;
  }
  browserView.setBounds({
    x: Math.round(bounds.x),
    y: Math.round(bounds.y),
    width: Math.round(bounds.width),
    height: Math.round(bounds.height),
  });
}

// ---------------------------------------------------------------- IPC

function registerIpc(win) {
  // 无边框窗口的三件套：没有系统标题栏，就必须自己提供这些能力
  ipcMain.handle("window:minimize", () => {
    win.minimize();
    return true;
  });
  ipcMain.handle("window:toggle-maximize", () => {
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
    return win.isMaximized();
  });
  ipcMain.handle("window:close", () => {
    win.close();
    return true;
  });

  // 主题切换时同步窗口底色。无边框窗口在缩放/最大化/还原的瞬间会露出底色，
  // 不同步的话换个主题就会闪一下另一种颜色。
  ipcMain.handle("window:background", (_event, color) => {
    if (typeof color === "string" && /^#[0-9a-fA-F]{3,8}$/.test(color)) {
      win.setBackgroundColor(color);
    }
    return true;
  });

  ipcMain.handle("browser:set-bounds", (_event, bounds) => {
    placeBrowserView(bounds);
    return true;
  });

  ipcMain.handle("browser:set-visible", (_event, visible) => {
    viewVisible = Boolean(visible);
    if (!viewVisible) placeBrowserView(null);
    return true;
  });

  /**
   * 清空内嵌浏览器的登录态。
   *
   * 内核那边清的是配置库和它自己持有的 Playwright 上下文，而真正持久的登录态
   * 住在 persist:douyin 这个 session 里 —— 不在这里清掉，重启后登录依旧在，
   * 用户看到的就是"点了清空 Cookie 但没生效"。
   * 清完顺手刷一次当前页面，否则页面里还挂着旧的登录状态。
   */
  ipcMain.handle("browser:clear-cookies", async () => {
    if (!browserView) return { ok: false, error: "浏览器视图尚未就绪" };
    try {
      const { session } = browserView.webContents;
      await session.clearStorageData({ storages: ["cookies"] });
      const url = browserView.webContents.getURL();
      if (/^https?:/i.test(url)) browserView.webContents.reload();
      return { ok: true };
    } catch (error) {
      log("清空内嵌浏览器 Cookie 失败：", error);
      return { ok: false, error: String(error?.message || error) };
    }
  });

  ipcMain.handle("app:info", () => ({
    apiBase,
    token: kernelToken,
    cdpPort: Number(process.env.DY_CDP_PORT || 0),
    projectRoot,
    version: app.getVersion(),
  }));

  ipcMain.handle("dialog:directory", async () => {
    const result = await dialog.showOpenDialog({ properties: ["openDirectory"] });
    return result.canceled ? "" : result.filePaths[0] || "";
  });
}

// ---------------------------------------------------------------- 生命周期

async function bootstrap() {
  // 所有 webContents（主窗口 + 内嵌浏览器视图）统一装上协议白名单，
  // 避免抖音页面拉起 App 时把系统引到 Microsoft Store。
  app.on("web-contents-created", (_event, contents) => {
    const label = typeof contents.getType === "function" ? contents.getType() : "webContents";
    guardWebContents(contents, {
      label,
      onBlocked: (url, kind, info = {}) => {
        const times = info.times || 1;
        const suffix = times > 1 ? `（累计 ${times} 次，同类不再逐条记录）` : "";
        log(`[${label}] 已拦截外部协议（${kind}）：${url.slice(0, 120)}${suffix}`);
        kernelNote(
          `已拦截外部协议跳转（${kind}，不是程序故障）：${url.slice(0, 120)}${suffix}`,
          "warn"
        );
      },
      onExternal: (url) => {
        log(`[${label}] 在系统浏览器中打开：${url.slice(0, 120)}`);
      },
    });
  });

  // POC 实测：没有可用 GPU 时（远程桌面 / 沙箱 / CI）GPU 进程反复崩溃会拖死 Electron。
  // 这个程序展示的是网页内容，关掉硬件加速没有可见损失。
  app.disableHardwareAcceleration();
  app.commandLine.appendSwitch("disable-gpu");
  app.commandLine.appendSwitch("disable-software-rasterizer");
  app.commandLine.appendSwitch("no-sandbox");

  const cdpPort = Number(process.env.DY_CDP_PORT || (await freePort()));
  process.env.DY_CDP_PORT = String(cdpPort);
  app.commandLine.appendSwitch("remote-debugging-port", String(cdpPort));
  app.commandLine.appendSwitch("remote-allow-origins", "*");

  await app.whenReady();

  let info;
  try {
    info = await startKernel(cdpPort);
    kernelToken = info.token;
    log("内核就绪：", info.apiBase);
  } catch (error) {
    log("内核启动失败：", error.message);
    await dialog.showErrorBox("无法启动内核", error.message);
    app.quit();
    return;
  }

  const win = createMainWindow();
  registerIpc(win);
  createBrowserView(win, cdpPort);

  win.on("closed", () => {
    if (browserView) {
      browserView.webContents.close();
      browserView = null;
    }
  });
}

app.on("window-all-closed", () => {
  stopKernel();
  setTimeout(() => app.quit(), 500);
});

app.on("before-quit", () => stopKernel());

process.on("uncaughtException", (error) => {
  log("未捕获异常：", error);
});

bootstrap();
