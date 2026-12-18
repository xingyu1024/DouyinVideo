/**
 * Electron 主进程：窗口外壳 + Python 内核的进程编排 + 内嵌浏览器视图。
 *
 * 职责边界刻意做得很窄：**这里没有任何业务逻辑**。
 * 采集、下载、配置读写全在 Python 内核里，Electron 只做三件事：
 *   1. 把内核拉起来，拿到它的端口；
 *   2. 提供窗口，并把界面需要的 API 地址 / 令牌注入给渲染进程；
 *   3. 提供一个可被 Playwright 接管的内嵌浏览器视图。
 *
 * 内嵌视图的两个开关（Electron 38.8.6 上实测）：
 *   remote-debugging-port  暴露 DevTools 端点，打包态也必须开（见 D78）
 *   remote-allow-origins   Chromium 111+ 的 WebSocket 来源校验。Playwright 的握手
 *                          **不带 Origin**，默认不开也能接管；它只放行真实网页，
 *                          所以只在 DY_CDP_ALLOW_ORIGINS=1 时开（给外部 DevTools 调试）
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
const {
  APP_NAME,
  LEGACY_APP_NAME,
  migrateLegacyUserData,
  resolveDataRoot,
} = require("./data-root");
const { buildPlan } = require("./kernel-launch");
const {
  decideMode,
  updateSourcePresent,
  attachUpdater,
  describeUpdateError,
  startUpdateDownload,
  installUpdateAndQuit,
  FEED_ENV,
} = require("./updater");
const { isolateWindowsCwd } = require("./runtime-cwd");

// 必须在创建任何 BrowserWindow 之前改；Chromium 按 CWD 决定拼写目录位置。
isolateWindowsCwd();

// ---------------------------------------------------------------- 路径与工具

const here = __dirname;                                   // ui/electron
const uiRoot = path.resolve(here, "..");                  // ui/
const projectRoot = path.resolve(uiRoot, "..");           // 项目根

// 必须在第一次读取 userData 之前定名。打包后的 package.json 只有包名
// `douyin-downloader-ui`，Electron 默认会把用户数据落到
// `%APPDATA%\douyin-downloader-ui`，与产品名和文档不一致。
app.setName(APP_NAME);
// userData 一旦被 Electron 读取就会缓存，不能用 setName 前的 getPath 反推旧目录。
// 旧版本目录名来自 package.json 的包名，这里显式拼出来即可。
const legacyUserDataDir = path.join(app.getPath("appData"), LEGACY_APP_NAME);

const DIST_DIR = path.join(uiRoot, "dist");
const DEV_URL = process.env.VITE_DEV_URL || "http://127.0.0.1:5173";
const DEV_MODE = process.env.DY_DEV === "1";
/** 打包分支验收开关：冻结内核所在目录（含 douyin-kernel.exe），仅开发时使用。 */
const KERNEL_OVERRIDE = process.env.DY_KERNEL_DIR || "";
/**
 * 只给测试的令牌出口：界面 e2e 要直接调内核接口，就得拿到这一次随机生成的令牌。
 *
 * 以前它从外壳日志里那行 argv 抠（`--token …`），而 argv 正是这次要堵的漏——同机
 * 任何进程都能枚举。改成"外壳把令牌写进这个文件"后，argv 与日志里都没有它，
 * 而这个变量没设时（生产路径）一个字节都不落盘。
 */
const TOKEN_FILE = process.env.DY_TOKEN_FILE || "";

/**
 * 窗口底色。必须与 `ui/src/theme/tokens.js` 的 `themes.dark.bgBase` 一致 ——
 * 无边框窗口在缩放/最大化时会露出这层底色，两边不一致就会闪一下别的颜色。
 * 主进程是 CommonJS，import 不了 ESM 令牌，所以这里留一份，
 * 由 `tests/test_ui_style.py` 断言两处相等（改一处忘了另一处会红）。
 *
 * 下面内核启动失败页里的几个灰是例外：那是个独立的静态 HTML 字符串，
 * 不参与主题，也不该继承设计令牌，故不纳入守卫。
 */
const WINDOW_BG = "#080B15";

let kernel = null;          // 子进程句柄
let browserView = null;     // 内嵌浏览器视图
let apiBase = "";
let viewVisible = true;
let dataRootInfo = null;    // 数据根判定结果（bootstrap 里算一次，之后不再变）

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
 * 令牌走 stdin（`--token-stdin`）：argv 会被同机任何进程读到，日志与进程列表各抄一份。
 */
function startKernel(cdpPort) {
  const token = crypto.randomBytes(24).toString("hex");
  if (TOKEN_FILE) {
    try {
      fs.writeFileSync(TOKEN_FILE, token);
    } catch (error) {
      log("令牌文件写不进去（DY_TOKEN_FILE）：", error?.message || error);
    }
  }
  const plan = buildPlan({
    // DY_KERNEL_DIR 是打包分支的验收开关：指向一个冻结内核目录（里面有
    // douyin-kernel.exe），让真外壳在出包之前就能跑打包那条路。
    // 设计稿 §5 写死了"源码态通过不算冻结态通过"，没有这个口子就只能等 M4。
    isPackaged: app.isPackaged || Boolean(KERNEL_OVERRIDE),
    resourcesPath: process.resourcesPath,
    // 开关给的是"装着 douyin-kernel.exe 的那个目录"（PyInstaller onedir 的产物），
    // 比让它伪装成 resourcesPath 少一层歧义。
    kernelExe: KERNEL_OVERRIDE ? path.join(KERNEL_OVERRIDE, "douyin-kernel.exe") : "",
    projectRoot,
    // 真打包态 DIST_DIR 落在只读 asar 里，内核读不进去，所以留空让 buildPlan
    // 按 resourcesPath 取解包出来的那一份；验收开关下用仓库里的 ui/dist 就好。
    uiDist: app.isPackaged ? "" : DIST_DIR,
    devMode: DEV_MODE,
    cdpPort,
  });
  // 源码态才需要解释器；打包态 plan.command 就是冻结 exe，找不到它没有回退可言
  const python = plan.command || findPython();
  const args = plan.args;
  if (plan.script) args.unshift(plan.script);
  // 内核同时兼任静态资源服务器（dist）；开发模式下由 vite 提供界面，不必传
  if (plan.staticDir) args.push("--static", plan.staticDir);

  log(`启动内核（${plan.source}）：`, python, args.join(" "));
  // 显式传递编码 + 清代理（bootstrap.py 会再兜底一次，这里双重保险）
  const spawnEnv = { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8" };
  for (const key of ["HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY",
                     "http_proxy", "https_proxy", "all_proxy"]) {
    delete spawnEnv[key];
  }
  spawnEnv.NO_PROXY = "*";
  spawnEnv.no_proxy = "*";
  // 数据根由外壳判定（data-root.js / 设计稿 M2c），内核只认这一个变量。
  // 开发态 root 是空串，不注入 —— 内核自己按仓库根解析，行为与改造前一致。
  if (dataRootInfo && dataRootInfo.root) spawnEnv.DY_DATA_ROOT = dataRootInfo.root;
  const child = spawn(python, args, {
    // 打包态 projectRoot 落在只读 bundle 里，直接把数据根当工作目录；
    // 写入侧本来就不依赖 CWD（M2b），这里只是顺手去掉一个坑。
    cwd: (dataRootInfo && dataRootInfo.root) || projectRoot,
    env: spawnEnv,
    // stdin 不是摆设：它是令牌唯一的去路（内核按 --token-stdin 读一行）。
    stdio: ["pipe", "pipe", "pipe"],
    windowsHide: true,
  });
  kernel = child;
  // 写完就关：内核按"读到一行"取令牌，留着写端等于让它一直等。
  // 起不来时这一发是 EPIPE，真正的报错由 stderr / exit 那条路讲给用户。
  child.stdin.on("error", () => {});
  child.stdin.end(`${token}\n`);

  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      // 超时必须当场收掉子进程：失败路径会直接 app.quit()，
      // 而 stopKernel 的强杀是延迟执行的兜底，等不到（见 killKernelChild）。
      killKernelChild(child);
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

/**
 * 立即收掉内核子进程（连同它拉起的浏览器进程树）。
 *
 * 为什么不能只靠 `stopKernel()` 里那个 1200ms 的强杀兜底：那条路是**延迟**执行
 * 的，给内核留出优雅收尾的时间；而启动超时之后 `bootstrap()` 会直接
 * `app.quit()`，Electron 不会等这个定时器，于是内核活下来，下一次启动就有两个
 * 内核抢同一个数据根、SQLite 文件和 CDP 端口。
 *
 * Windows 上 `child.kill()` 只终止直接子进程，Chromium 那些孙进程还在，所以
 * 再补一发 `taskkill /T`（用 `stdio: "ignore"`，不捕获输出）。
 */
function killKernelChild(child) {
  if (!child || child.killed) return;
  try {
    child.kill();
  } catch {
    /* 已经退出了 */
  }
  if (process.platform === "win32" && child.pid) {
    try {
      spawn("taskkill", ["/pid", String(child.pid), "/T", "/F"],
            { stdio: "ignore", windowsHide: true });
    } catch {
      /* 尽力而为：强杀失败也不该盖住"启动超时"这个真正的错误 */
    }
  }
}

let kernelToken = "";

function stopKernel({ wait = false } = {}) {
  if (!kernel || kernel.killed) return Promise.resolve();
  log("正在停止内核…");
  const child = kernel;
  try {
    // 先礼貌地请求退出：让内核有机会收尾（关闭浏览器、写日志）
    fetch(`${apiBase}/api/system/shutdown`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Auth-Token": kernelToken },
    }).catch(() => {});
  } catch {
    /* 忽略：此时的目标只是尽力而为 */
  }
  const killTimer = setTimeout(() => {
    if (child && !child.killed) killKernelChild(child);
  }, 1200);
  if (!wait) return Promise.resolve();
  return new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(killTimer);
      clearTimeout(hardTimer);
      resolve();
    };
    const hardTimer = setTimeout(() => {
      if (child && !child.killed) killKernelChild(child);
      finish();
    }, 5000);
    child.once("exit", finish);
    child.once("close", finish);
    if (child.exitCode !== null || child.signalCode !== null) finish();
  });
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

/**
 * 主窗口的模块级引用，只为一件事：主进程要能主动往界面推消息（更新进度）。
 * 其余地方都还是用参数传 win —— 那些调用点本来就在窗口生命周期里。
 */
let mainWindow = null;

function createMainWindow() {
  // DY_WIN=WxH：测试探针用——不改代码就能起一个指定尺寸的窗口
  const m = /^(\d+)x(\d+)$/.exec(process.env.DY_WIN || "");
  const win = new BrowserWindow({
    width: m ? Number(m[1]) : 1320,
    height: m ? Number(m[2]) : 880,
    minWidth: 900,
    minHeight: 700,
    // 与界面底色一致（WINDOW_BG）：最大化/还原的瞬间不会闪一下白底
    backgroundColor: WINDOW_BG,
    // 窗口与任务栏图标。**必须显式给**：打包态 exe 自己带图标，但开发态
    // （`electron .`）跑的是 node_modules 里那份 electron.exe，不给这一行
    // 任务栏就是 Electron 的原子图标。文件在 resources/ 下、随 asar 一起打进去，
    // `here` 是 ui/electron，与 electron-builder.yml 的 icon 指向同一个文件。
    icon: path.join(here, "resources", "icon.ico"),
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

  // 渲染进程崩了 = 白屏挂死，用户唯一出路是杀进程（2026-10-08 22:00 实拍：
  // 切换窗口回来后整页白）。以前这里什么都没接：白屏期间内核还在对着已死的
  // 驱动跑批量任务，0.2 秒刷完剩余 96 位主播。崩因（crashed / oom / killed）
  // 由内核收进统一日志，排查时只看一处；正常退出（clean-exit）不重载。
  win.webContents.on("render-process-gone", (_event, details) => {
    const reason = (details && details.reason) || "unknown";
    log("界面渲染进程消失：", reason);
    kernelNote(`界面渲染进程消失（${reason}），已自动重载`, "warn");
    if (reason !== "clean-exit" && !win.isDestroyed()) win.webContents.reload();
  });

  mainWindow = win;
  win.on("closed", () => {
    if (mainWindow === win) mainWindow = null;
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
      // 与主窗口同理：这里也关掉拼写检查，否则 Electron 会在进程 CWD
      // （测试时是仓库根或 ui/）落一份拼写字典目录，凭空多出乱码文件夹
      spellcheck: false,
    },
  });
  view.setBackgroundColor(WINDOW_BG);
  win.contentView.addChildView(view);
  view.webContents.loadURL(`${apiBase}/__browser_view`);

  view.webContents.setWindowOpenHandler(() => ({ action: "deny" }));
  // 视图崩了同样要自己站起来：内核那侧 Playwright 接的是这个页面，它死了驱动
  // 就断（`Connection closed while reading from the driver` 的真身）。重载之后
  // 标记页会在几秒内回到 target 列表，正好落进内核重连接（reconnect）的等待窗口。
  view.webContents.on("render-process-gone", (_event, details) => {
    const reason = (details && details.reason) || "unknown";
    log("浏览器视图渲染进程消失：", reason);
    kernelNote(`浏览器视图渲染进程消失（${reason}），已自动重载`, "warn");
    if (reason !== "clean-exit" && !view.webContents.isDestroyed()) {
      view.webContents.reload();
    }
  });
  // 视图加载失败（多半是内核还没起来就被拉起重载）：隔两秒再试一次，
  // 否则这块区域会一直停在错误页上，内核的接管目标永远等不回来。
  view.webContents.on("did-fail-load", (_event, code) => {
    if (code === -3) return;  // -3 = 主动取消（abort），不是失败
    log("浏览器视图加载失败：", code, "，两秒后重试");
    setTimeout(() => {
      if (!view.webContents.isDestroyed()) view.webContents.loadURL(`${apiBase}/__browser_view`);
    }, 2000);
  });
  browserView = view;
  setupCookieBridge(view);
  log("浏览器视图就绪，CDP 端口：", cdpPort);
  return view;
}

// ---------------------------------------------------------------- cookie 桥
//
// **登录态的真正持有者是这个分区（persist:douyin），不是内核。**
// 内核那边用 Playwright connect_over_cdp 接管后，看到的只有默认上下文
// （主窗口那份）—— 实测那里 0 条 cookie，而真实分区里有 50 条含 sessionid。
// 也就是说内核读不到、也写不进真正的登录态，只能由拥有 session 的这一侧来同步：
//
//   浏览器 session  ──POST /api/cookies/import──▶  配置库（下载器与界面读它）
//   配置库          ──GET  /api/cookies/export──▶  session（只在浏览器没登录时补）
//
// 触发时机：视图就绪后先拉一次、cookie 一变就推（节流）、外加 30 秒兜底轮询。
// 用户扫完码的那一刻，界面上的登录态就自动翻过来，不用再点任何按钮。

const LOGIN_COOKIE_NAMES = new Set([
  "sessionid", "sessionid_ss", "sid_tt", "sid_guard", "uid_tt",
]);
const COOKIE_PUSH_DELAY = 1500;      // changed 事件很密（滚一下就来一次），攒一攒
const COOKIE_PUSH_INTERVAL = 30000;  // 兜底：万一 changed 事件漏了
/** 退出前最后一次同步登录态的等待上界：超了就直接退，别把退出搭进去。 */
const QUIT_COOKIE_BUDGET = 1500;

let cookieTimer = null;
let cookieTicker = null;
let cookieSignature = "";

async function kernelApi(path, init = {}) {
  if (!apiBase || !kernelToken) return null;
  try {
    const response = await fetch(`${apiBase}${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        "X-Auth-Token": kernelToken,
        ...(init.headers || {}),
      },
    });
    return await response.json();
  } catch {
    // 内核还没就绪或正在退出：同步失败无所谓，下次触发再来
    return null;
  }
}

/** Electron 的 cookie → 内核/Playwright 的结构。 */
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
    // Electron 给的是 expirationDate（秒），内核要 expires；会话 cookie 记 -1
    expires: typeof cookie.expirationDate === "number" ? cookie.expirationDate : -1,
    httpOnly: Boolean(cookie.httpOnly),
    secure: Boolean(cookie.secure),
    ...(sameSite ? { sameSite } : {}),
  };
}

/** 内核的结构 → Electron 的 cookie（只在往浏览器里补的时候用）。 */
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
  // 负数（会话 cookie）或缺省的过期时间不要塞进去，否则会被当成已过期
  if (typeof cookie.expires === "number" && cookie.expires > 0) {
    item.expirationDate = cookie.expires;
  }
  return item;
}

/** 内容指纹：没变就不必打扰内核（每 30 秒全量写一遍库没意义）。 */
function signatureOf(cookies) {
  return cookies
    .map((c) => `${c.name}=${c.value}`)
    .sort()
    .join("&");
}

async function pushCookies(reason) {
  const view = browserView;
  if (!view) return;
  let list = [];
  try {
    list = await view.webContents.session.cookies.get({});
  } catch (error) {
    log("读取浏览器 cookie 失败：", error?.message || error);
    return;
  }
  const cookies = list.filter((c) => c && c.name).map(toKernelCookie);
  const signature = signatureOf(cookies);
  if (signature === cookieSignature) return;   // 和上次**推成功过**的一样，跳过
  const result = await kernelApi("/api/cookies/import", {
    method: "POST",
    body: JSON.stringify({ cookies, reason }),
  });
  // 指纹只在推成功之后才落地。kernelApi 在内核还没就绪时会回 null，而它的注释
  // 指着"下次触发再来"：先写指纹等于把这句话作废 —— 这一份登录态要等浏览器里的
  // cookie 自己再变一次才有机会补上，表现是"刚登录完界面还是未登录"，而且日志里
  // 一个字都没有。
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

/** 浏览器那边没登录、库里却有（换机器 / 手填过 cookie）时，反向补一份。 */
async function pullCookies() {
  const view = browserView;
  if (!view) return;
  const data = await kernelApi("/api/cookies/export");
  const list = Array.isArray(data?.cookies) ? data.cookies : [];
  if (!list.length) return;
  const session = view.webContents.session;
  const existing = await session.cookies.get({});
  // 浏览器里已经有登录凭据就别盖 —— 它比库里那份新鲜
  if (existing.some((c) => LOGIN_COOKIE_NAMES.has(c.name))) return;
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
  // 先把库里那份补进浏览器（缺登录态时才写），再把浏览器的现状同步回库
  pullCookies().then(() => pushCookies("startup")).catch(() => {});
}

function stopCookieBridge() {
  if (cookieTimer) clearTimeout(cookieTimer);
  if (cookieTicker) clearInterval(cookieTicker);
  cookieTimer = cookieTicker = null;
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

/**
 * 这个 IPC 调用是不是外壳自己的页面发来的。
 *
 * `app:info` 回的是 apiBase + 令牌 + CDP 端口，等于把内核的钥匙交出去。界面只有
 * 两个来源：生产态由内核自己发（与 apiBase 同源），开发态由 vite 发（跨源，端口写在
 * `VITE_DEV_URL`）。挡的是主窗口里被塞进来的第三方 frame —— 内嵌浏览器视图没有
 * preload，本来就够不到这条桥（见 createBrowserView）。
 */
function isShellFrame(event, win) {
  if (event.sender !== win.webContents) return false;
  const frame = event.senderFrame;
  const url = (frame && frame.url) || "";
  // 导航还没提交（about:blank / 空）：窗口本身是我们的，此时没有"来源"可判
  if (!url || url === "about:blank") return true;
  let origin = "";
  try {
    origin = new URL(url).origin;
  } catch {
    return false;
  }
  if (!origin || origin === "null") return false;   // data: / blob: 这类不透明来源
  return [DEV_MODE ? DEV_URL : "", apiBase]
    .filter(Boolean)
    .some((base) => {
      try {
        return new URL(base).origin === origin;
      } catch {
        return false;
      }
    });
}

/* 界面偏好（主题 / 密度 / 动效）落在 userData 下的 ui-prefs.json。
   界面加载自内核的随机端口（http://127.0.0.1:<port>），localStorage 按端口
   分档，重启端口一变偏好就"丢"；只有文件跟着数据根走才能跨重启保留。 */
const UI_PREFS_FILE = "ui-prefs.json";

function sanitizeUiPrefs(raw) {
  const out = {};
  if (!raw || typeof raw !== "object") return out;
  if (raw.theme === "light" || raw.theme === "dark") out.theme = raw.theme;
  if (raw.density === "comfortable" || raw.density === "compact") out.density = raw.density;
  if (raw.motion === "reduce" || raw.motion === "full") out.motion = raw.motion;
  return out;
}

function uiPrefsPath() {
  return path.join(app.getPath("userData"), UI_PREFS_FILE);
}

function readUiPrefs() {
  try {
    return sanitizeUiPrefs(JSON.parse(fs.readFileSync(uiPrefsPath(), "utf8")));
  } catch {
    return {};
  }
}

function writeUiPrefs(patch) {
  const next = { ...readUiPrefs(), ...sanitizeUiPrefs(patch) };
  const file = uiPrefsPath();
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    const tmp = `${file}.tmp`;
    fs.writeFileSync(tmp, JSON.stringify(next, null, 2), "utf8");
    fs.renameSync(tmp, file);
  } catch (error) {
    log("界面偏好保存失败：", error.message);
  }
  return next;
}

function registerIpc(win) {
  // 界面偏好：同步读（首帧挂载前就要定主题）、异步写（点一下立即落盘）
  ipcMain.on("ui-prefs:get", (event) => {
    event.returnValue = readUiPrefs();
  });
  ipcMain.on("ui-prefs:set", (_event, patch) => {
    writeUiPrefs(patch);
  });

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
      // 浏览器清干净了，库里那份也要跟着清：指纹先作废，否则"和上次一样"会被跳过
      cookieSignature = "";
      await pushCookies("cleared");
      return { ok: true };
    } catch (error) {
      log("清空内嵌浏览器 Cookie 失败：", error);
      return { ok: false, error: String(error?.message || error) };
    }
  });

  ipcMain.handle("app:info", (event) => {
    if (!isShellFrame(event, win)) {
      const from = ((event.senderFrame && event.senderFrame.url) || "").slice(0, 120);
      log("app:info 被拒（来源不是外壳页面）：", from);
      kernelNote(`app:info 调用被拒（来源不是外壳页面：${from || "未知"}）`, "warn");
      return { apiBase: "", token: "", cdpPort: 0, projectRoot: "", version: app.getVersion() };
    }
    return {
      apiBase,
      token: kernelToken,
      cdpPort: Number(process.env.DY_CDP_PORT || 0),
      projectRoot,
      version: app.getVersion(),
    };
  });

  ipcMain.handle("app:update-info", () => updateSnapshot());

  /**
   * 进程内存读数（T12）。界面只在「数据与诊断」打开时轮询，主进程不推、不常驻。
   *
   * 为什么必须走这条桥：`app.getAppMetrics()` 只有主进程拿得到，内核是另一个
   * 进程 —— 它看不见渲染进程与 GPU 的账（探针那边是按 pid 采的，产品里此前
   * 一片空白，用户报"内存高"时只能另起探针）。
   *
   * 单位：Electron 给的 `workingSetSize` 是 **KB**，这里统一换成字节交给界面，
   * 与内核侧 bytes 口径一致，界面只负责格式化。
   */
  ipcMain.handle("app:metrics", (event) => {
    if (!isShellFrame(event, win)) return { ok: false, processes: [], total: 0, at: "" };
    try {
      const processes = app.getAppMetrics().map((item) => {
        const memory = item.memory || {};
        return {
          type: String(item.type || ""),
          pid: item.pid,
          workingSet: (memory.workingSetSize || 0) * 1024,
          peak: (memory.peakWorkingSetSize || 0) * 1024,
        };
      });
      const total = processes.reduce((sum, item) => sum + item.workingSet, 0);
      return { ok: true, processes, total, at: new Date().toISOString() };
    } catch (error) {
      log("读取进程内存失败：", error?.message || error);
      return { ok: false, processes: [], total: 0, at: "" };
    }
  });

  ipcMain.handle("app:update-check", async () => {
    if (!updaterInstance) return updateSnapshot();
    if (manualUpdatePromise) return manualUpdatePromise;

    const pending = beginManualUpdate();
    try {
      await updaterInstance.checkForUpdates();
    } catch (error) {
      // checkForUpdates() 自身 reject 时通常不会再有 error 事件；
      // 正常 resolve 不能当作成功，终态只认事件或 30 秒超时。
      // 原文只进日志，界面上给分类后的那句（electron-updater 会喷整段响应头）。
      const raw = error?.message ? String(error.message) : String(error);
      log("更新检查失败：", raw);
      kernelNote(`更新检查失败：${raw}`, "warn");
      recordUpdaterEvent({
        state: "error",
        message: describeUpdateError(raw),
      });
    }
    return pending;
  });

  // 用户在确认框上点了「立即更新」。只有安装版走得到这里 —— portable/fallback
  // 压根不允许程序改写自己所在的目录（见 updater.js 顶部那段）。
  ipcMain.handle("app:update-download", () => {
    if (!updaterInstance || updaterMode !== "installed") return updateSnapshot();
    if (activeDownload) return updateSnapshot();
    const { promise, cancel } = startUpdateDownload(updaterInstance, { log });
    activeDownload = { cancel };
    promise
      .then(() => {
        activeDownload = null;
      })
      .catch((error) => {
        activeDownload = null;
        // 用户自己点取消不算失败：那条路由 update-cancelled 事件把状态推回确认屏。
        const raw = error?.message ? String(error.message) : String(error);
        log("更新下载失败：", raw);
        kernelNote(`更新下载失败：${raw}`, "warn");
        recordUpdaterEvent({ state: "error", message: describeUpdateError(raw) });
      });
    return updateSnapshot();
  });

  ipcMain.handle("app:update-cancel", () => {
    if (activeDownload) activeDownload.cancel();
    return updateSnapshot();
  });

  ipcMain.handle("app:update-install", async () => {
    if (!updaterInstance) return updateSnapshot();
    await installUpdateAndQuit(updaterInstance, {
      prepareQuit: () => stopKernel({ wait: true }),
      log,
    });
    return updateSnapshot();
  });

  ipcMain.handle("dialog:directory", async () => {
    const result = await dialog.showOpenDialog({ properties: ["openDirectory"] });
    return result.canceled ? "" : result.filePaths[0] || "";
  });
}

// ---------------------------------------------------------------- 自动更新
//
// 判定形态、比版本、挂事件全在 ./updater.js（纯函数才能逐条测）。这里只管两件事：
// 没配更新源就压根不启动它，以及什么时候去查。
//
// 延迟查是因为 checkForUpdates 要走网络（哪怕只读一个 latest.yml）：窗口一加载就查，
// 会跟内核启动、cookie 桥同步挤在同一段时间里，用户感知到的"刚打开有点卡"就是叠出来的。
// 另外 electron-updater 在源码态会直接报错，所以 devMode 一律判成 off、不 require 它。

const UPDATE_CHECK_DELAY = 8000;

let updaterInstance = null;
let updaterMode = "off";
let updaterHint = "";
let updaterState = { state: "off", message: "源码运行，请通过 Git 更新。" };
let manualUpdateCheck = false;
let manualUpdatePromise = null;
let manualUpdateResolve = null;
let manualUpdateTimer = 0;
let activeDownload = null;

function updateSnapshot() {
  const state = updaterState.state || "idle";
  return {
    ok: state !== "error",
    mode: updaterMode,
    source: dataRootInfo ? dataRootInfo.source : "dev",
    version: app.getVersion(),
    latestVersion: updaterState.version || "",
    state,
    message: updaterState.message || "",
    hint: updaterHint,
    // 弹框要靠这几个字段决定显示"立即更新"还是进度条还是"重启安装"
    action: updaterState.action || "",
    title: updaterState.title || "",
    percent: Number(updaterState.percent) || 0,
    bytesPerSecond: Number(updaterState.bytesPerSecond) || 0,
    transferred: Number(updaterState.transferred) || 0,
    total: Number(updaterState.total) || 0,
  };
}

/**
 * 把一次更新事件折进 updaterState。
 *
 * `downloading` 单独一支：进度事件只带数字，没有 version / title / message，
 * 直接覆盖会把"发现新版本 1.0.5"那行字冲成空白，弹框就变成一根没有说明的进度条。
 */
function shapeUpdaterState(event = {}, previous = {}) {
  const state = event.state || "idle";
  if (state === "downloading") {
    return Object.assign({}, previous, {
      state,
      percent: Number(event.percent) || 0,
      bytesPerSecond: Number(event.bytesPerSecond) || 0,
      transferred: Number(event.transferred) || 0,
      total: Number(event.total) || 0,
    });
  }
  return {
    state,
    message: event.message || "",
    version: event.version || "",
    action: event.action || "",
    title: event.title || "",
    percent: state === "downloaded" ? 100 : 0,
    bytesPerSecond: 0,
    transferred: 0,
    total: 0,
  };
}

/** 主动推给界面。窗口正在关时没人听是正常的，不该把主进程带崩。 */
function pushUpdaterEvent(snapshot) {
  try {
    if (mainWindow && !mainWindow.isDestroyed()) {
      mainWindow.webContents.send("update:event", snapshot);
    }
  } catch (error) {
    log("推送更新事件失败（忽略）：", error?.message || error);
  }
}

function finishManualUpdate(event = null) {
  if (event) {
    updaterState = shapeUpdaterState(event, updaterState);
    pushUpdaterEvent(updateSnapshot());
  }
  manualUpdateCheck = false;
  if (manualUpdateTimer) {
    clearTimeout(manualUpdateTimer);
    manualUpdateTimer = 0;
  }
  const resolve = manualUpdateResolve;
  manualUpdateResolve = null;
  manualUpdatePromise = null;
  if (resolve) resolve(updateSnapshot());
}

function recordUpdaterEvent(event = {}) {
  updaterState = shapeUpdaterState(event, updaterState);
  pushUpdaterEvent(updateSnapshot());
  if (manualUpdateCheck && ["latest", "available", "downloaded", "error"].includes(updaterState.state)) {
    finishManualUpdate();
  }
}

function beginManualUpdate() {
  if (manualUpdatePromise) return manualUpdatePromise;
  manualUpdateCheck = true;
  updaterState = shapeUpdaterState({ state: "checking", message: "正在检查更新…" }, updaterState);
  pushUpdaterEvent(updateSnapshot());
  manualUpdatePromise = new Promise((resolve) => {
    manualUpdateResolve = resolve;
    manualUpdateTimer = setTimeout(() => {
      finishManualUpdate({ state: "error", message: "更新检查超时，请稍后重试。" });
    }, 30000);
  });
  return manualUpdatePromise;
}

function startUpdater() {
  const { mode, why, hint } = decideMode({
    isPackaged: app.isPackaged,
    devMode: DEV_MODE,
    dataRootSource: dataRootInfo ? dataRootInfo.source : "dev",
  });
  updaterMode = mode;
  updaterHint = hint;
  updaterState = {
    state: mode === "off" ? "off" : "idle",
    message: mode === "off" ? why : (hint || why),
  };
  const feed = process.env[FEED_ENV] || "";
  if (mode === "off") {
    log(`更新检查：跳过（${why}）`);   // 源码态不写内核笔记：那时内核还没起
    return;
  }
  if (!feed && !updateSourcePresent(process.resourcesPath)) {
    // 源码态或没配 publish 的产物里没有 app-update.yml，更新这条路本来就是断的 ——
    // 这里让它安静地不动作，而不是每次启动喷一条错误。
    const message = `更新检查：没有更新源，跳过（${why}）`;
    updaterState = { state: "unavailable", message: "没有配置更新源，无法检查更新。", version: "" };
    log(message);
    kernelNote(message);
    return;
  }
  const updater = attachUpdater({
    mode,
    hint,
    currentVersion: app.getVersion(),
    resourcesPath: process.resourcesPath,
    log,
    note: kernelNote,
    dialog,
    app,
    // 手动检查由界面展示结果，避免便携版同时弹出原生提示框。
    shouldDialog: () => !manualUpdateCheck,
    // 安装版的确认、进度、重启全交给界面里那个更新弹框，主进程不再弹原生框。
    uiHandlesUpdate: mode === "installed",
    onEvent: recordUpdaterEvent,
    prepareQuit: () => stopKernel({ wait: true }),
  });
  if (!updater) {
    updaterState = {
      state: "unavailable",
      message: "更新器不可用，无法检查更新。",
      version: "",
    };
    return;
  }
  updaterInstance = updater;
  setTimeout(() => {
    if (manualUpdateCheck) return;
    updaterInstance
      .checkForUpdates()
      .catch((error) => log("更新检查没跑成（忽略）：", error?.message || error));
  }, UPDATE_CHECK_DELAY);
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

  // GPU 与 4K/HEVC 预览：实测 Electron 38 关掉硬件加速后，1080p 的 HEVC 还能靠软件解码
  // 预览，但 2160×3840 的 HEVC 会直接 videoWidth=0（一块黑框）——而抖音的 4K 又几乎只发
  // HEVC。所以这里默认**开着**硬件加速，让内置 <video> 走平台硬解，4K HEVC 能预览。
  //
  // 兜底保留：POC 时发现没有可用 GPU 的环境（远程桌面 / 沙箱 / CI）GPU 进程会反复崩溃、
  // 拖死整个 Electron（见本文件下方 --no-sandbox 那段同源的历史）。这类机器用
  // DY_GPU_OFF=1 显式退回"关硬件加速"的老行为——代价是那种机器上 4K HEVC 预览仍是黑框，
  // 但它们本来也扛不住 4K。PlatformHEVCDecoderSupport 只在 GPU 开着时才有意义，是替
  // 其它机器拿到 HEVC 硬解的保险（本机硬件加速一开就已经硬解，这句属无害空转）。
  if (process.env.DY_GPU_OFF === "1") {
    app.disableHardwareAcceleration();
    app.commandLine.appendSwitch("disable-gpu");
    app.commandLine.appendSwitch("disable-software-rasterizer");
  } else {
    app.commandLine.appendSwitch("enable-features", "PlatformHEVCDecoderSupport");
  }

  // 关闭 Chromium 沙箱是 POC 阶段的沙箱环境权宜之计（见 POC 报告：GPU 进程反复
  // 崩溃、沙箱环境起不来）。**必须显式要求**才关，见下。
  //
  // 为什么不再跟着 DEV_MODE 自动关：--no-sandbox 是**进程级**全局开关，它同样作用
  // 于加载真实抖音页面的那个 WebContentsView。开发态跑的是线上页面，而主窗口一侧
  // 握着内核 token（preload 的 app:info），等于把一个纵深防御白送掉，只为省一个
  // 环境变量。开发流程不受影响：`yarn start:dev` 已经把这个变量带上（见
  // ui/package.json），e2e 也自己设了它。
  if (process.env.DY_ELECTRON_NO_SANDBOX === "1") {
    app.commandLine.appendSwitch("no-sandbox");
  }

  // CDP 调试端口在**打包态也必须开**：内核就是靠 connect_over_cdp 接管这个
  // Chromium 才拿到登录态与页面的（外壳无条件传 --cdp-port）。关掉它等于把
  // 「接管浏览器」整条功能砍掉，所以这里不能按 isPackaged 收窄。
  const cdpPort = Number(process.env.DY_CDP_PORT || (await freePort()));
  process.env.DY_CDP_PORT = String(cdpPort);
  app.commandLine.appendSwitch("remote-debugging-port", String(cdpPort));
  // Chromium 对 CDP 的 WebSocket 握手做**来源校验**：不带 Origin 头的连接放行，带了
  // 就按 remote-allow-origins 的名单比。Playwright 走的是前者，所以默认**不开**这个
  // 开关也能接管（实测 Electron 38.8.6 / Chromium 140：无 Origin 回 101，
  // `Origin: http://evil.example`、`null`、乃至端口自己的 Origin 一律 403）。
  // 浏览器发 WebSocket 一定带 Origin，因此 `*` 换来的只有"放行真实网页"这一条，
  // 正是 Chromium 111 加这道校验要挡的东西 —— 于是这里改成默认关上、只在显式要
  // 外部 DevTools 调试时开：从 Chrome 挂 http://127.0.0.1:<port>/devtools/… 的
  // 握手带 Origin，只有开了它才连得上。`remote-debugging-port` 本身不能按
  // isPackaged 收窄（见 D78），这个来源开关可以，而且默认就该关。
  if (process.env.DY_CDP_ALLOW_ORIGINS === "1") {
    app.commandLine.appendSwitch("remote-allow-origins", "*");
  }

  // 数据根判定必须排在 ready 之前：`app.setPath('userData')` 过了这个点就失效，
  // 而 Electron 自己的缓存、Cookie 分区（persist:douyin 的登录态就在里面）
  // 全部从 userData 派生。判一次定终身，同一次运行内不许变。
  dataRootInfo = resolveDataRoot({
    isPackaged: app.isPackaged,
    exeDir: path.dirname(app.getPath("exe")),
    userDataDir: app.getPath("userData"),
  });
  if (app.isPackaged && ["installed", "fallback"].includes(dataRootInfo.source)) {
    // appId 变成 DouyinVideo 后，老版本留下的 douyin-downloader-ui 目录
    // 不能静默变成"数据丢了"；能整体改名就改名，失败则继续读旧目录。
    const migrated = migrateLegacyUserData({
      legacyDir: legacyUserDataDir,
      targetDir: dataRootInfo.root,
    });
    if (migrated.migrated) {
      dataRootInfo = { ...dataRootInfo, why: `${dataRootInfo.why}；已迁移旧用户数据` };
      log("旧用户数据已迁移：", legacyUserDataDir, "->", dataRootInfo.root);
    } else if (migrated.reason === "target-exists") {
      dataRootInfo = {
        ...dataRootInfo,
        root: migrated.root,
        warn: true,
        why: `${dataRootInfo.why}；新用户目录已存在，继续使用旧目录以避免数据被空壳覆盖`,
      };
      log("目标用户目录已存在，继续使用旧用户目录：", migrated.root);
    } else if (migrated.reason === "failed") {
      dataRootInfo = {
        ...dataRootInfo,
        root: migrated.root,
        why: `${dataRootInfo.why}；旧用户数据迁移失败，继续使用旧目录：${migrated.error}`,
      };
      log("旧用户数据迁移失败，继续使用旧目录：", migrated.error);
    }
  }
  if (dataRootInfo.root) {
    fs.mkdirSync(dataRootInfo.root, { recursive: true });
    app.setPath("userData", dataRootInfo.root);
  }
  log("数据根：", dataRootInfo.why);

  // 同一个数据根只许一个实例（锁按 userData 目录分档，而 userData 刚被上面指到
  // 数据根，所以指向不同数据根的两份仍能并存）。双开的后果不是"多一个窗口"：
  // 两个内核抢同一份 SQLite 与同一个内嵌浏览器分区，用户看到第二个窗口什么都不对。
  // 必须在 whenReady 之前请求 —— 过了那个点 Electron 不再认这个锁。
  if (!app.requestSingleInstanceLock()) {
    log("已有一个实例在用这个数据根，本实例退出。");
    app.quit();
    return;
  }
  app.on("second-instance", () => {
    if (mainWindow && !mainWindow.isDestroyed()) {
      if (mainWindow.isMinimized()) mainWindow.restore();
      mainWindow.focus();
    }
  });

  await app.whenReady();

  let info;
  try {
    info = await startKernel(cdpPort);
    kernelToken = info.token;
    log("内核就绪：", info.apiBase);
    // 判定结果进内核的统一日志（排查时只看一处），回落那一档要标成 warn
    kernelNote(
      `数据根（外壳判定，${dataRootInfo.source}）：${dataRootInfo.why}`,
      dataRootInfo.warn ? "warn" : "info"
    );
  } catch (error) {
    log("内核启动失败：", error.message);
    await dialog.showErrorBox("无法启动内核", error.message);
    app.quit();
    return;
  }

  const win = createMainWindow();
  registerIpc(win);
  createBrowserView(win, cdpPort);
  startUpdater();
}

/**
 * 退出前的收尾，一次做完再放行退出。
 *
 * `before-quit` 里这些都是异步的：最后一次登录态同步是一发 fetch，内核收尾要等它
 * 自己关浏览器、写日志。以前不拦下退出事件（`app.on("before-quit", () => stopKernel())`），
 * 就等于让它们和 Electron 的退出流程赛跑 —— 窗口一关程序就没了，最后一次 cookie
 * 同步和内核的收尾日志一起丢掉。所以：拦下这一次 → 做完 → 再 quit 一次（第二次不拦）。
 *
 * 时间上界是显式的：cookie 那一发最多等 `QUIT_COOKIE_BUDGET`，内核那一发由
 * `stopKernel({ wait: true })` 里那两枚定时器兜着（1.2 秒强杀 / 5 秒放弃等待）。
 * 内嵌视图也在这里收，而不是在窗口 `closed` 时——那时登录态还没推完就先关了页面，
 * 正好把要抢的那一发 fetch 挡在前面。
 */
let quitting = false;

async function finishQuit() {
  stopCookieBridge();
  await Promise.race([
    pushCookies("quit").catch(() => {}),
    new Promise((resolve) => setTimeout(resolve, QUIT_COOKIE_BUDGET)),
  ]);
  if (browserView) {
    browserView.webContents.close();
    browserView = null;
  }
  await stopKernel({ wait: true });
  app.quit();
}

app.on("window-all-closed", () => {
  app.quit();
});

app.on("before-quit", (event) => {
  if (quitting) return;
  quitting = true;
  event.preventDefault();
  finishQuit();
});

process.on("uncaughtException", (error) => {
  log("未捕获异常：", error);
});

bootstrap();
