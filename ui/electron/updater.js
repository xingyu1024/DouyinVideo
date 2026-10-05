"use strict";

/**
 * 自动更新怎么选（打包设计稿 M5）。
 *
 * 一句话规则：**安装版能自我更新，其余两种只提示**。
 *
 * 只提示不是"做不到下载"，而是这两种形态都不该让程序改写自己所在的目录：
 *   - portable：整份解压目录就是数据根（决策记录 D35），"随手拷走"是它的价值。
 *     一个会后台改写自己的程序恰好把这个性质打破 —— 拷到 U 盘的那份被升了一半，
 *     另一台机器再打开就是混合版本。
 *   - fallback：标记在但目录不可写，数据已经回落到用户目录。这种情况下
 *     自我更新根本装不回去（装到只读位置必然失败），不如把话说清楚。
 *
 * 更新源不在这里写死。electron-builder 只有在 `publish` 段存在时才会往
 * `resources/app-update.yml` 落配置，electron-updater 运行时读的就是这个文件；
 * M5 已把 publish 指向真实远端，所以打包态这个文件存在、安装版会自动查
 * GitHub Releases —— `updateSourcePresent()` 仍是那道闸：**没配置就安静地不查**，
 * 源码态与没配 publish 的产物都不会产生任何网络请求。
 *
 * `decideMode()` / `compareVersions()` / `updateSourcePresent()` / `planFor()`
 * 都是纯函数（探测结果当参数注入），分支在 tools/test_updater.py 里逐条可测；
 * 带副作用的只有 attachUpdater()，而它接的是注入进来的 updater / dialog / app，
 * 所以真机上要用的那条事件链路也能拿假对象验。
 */

const fs = require("node:fs");
const path = require("node:path");

/** 离线自建源用的环境变量：指一个放着 latest.yml 的目录或 URL。 */
const FEED_ENV = "DY_UPDATE_FEED";

/** electron-builder 落更新配置的文件名（相对 resources 目录）。 */
const UPDATE_CONFIG_FILE = "app-update.yml";

/**
 * 三种形态：不查 / 自我更新 / 只报信。
 *
 * `dataRootSource` 吃的是 data-root.js 判定出来的那个信号，不是"有没有 PORTABLE
 * 标记"——两个模块共用一个真相，才不会出现在"数据在用户目录、exe 在只读位置"
 * 时还按 portable 去自我改写的情况。
 */
function decideMode({ isPackaged = false, devMode = false, dataRootSource = "dev" } = {}) {
  if (!isPackaged || devMode) {
    return { mode: "off", why: "源码态不查更新", hint: "" };
  }
  if (dataRootSource === "portable") {
    return {
      mode: "notify",
      why: "portable：整份解压目录就是数据根，自我更新会打破'随手拷走'，只报信",
      hint: "请重新下载 zip 并整份替换解压目录。",
    };
  }
  if (dataRootSource === "fallback") {
    return {
      mode: "notify",
      why: "exe 所在目录不可写（数据根已回落用户目录），装不回去，只报信",
      hint: "当前目录不可写：请把程序挪到可写目录，或改用安装包。",
    };
  }
  return {
    mode: "installed",
    why: "安装版走 electron-updater，可下载并重启安装",
    hint: "下载完成后重启即装新版。",
  };
}

/**
 * 点分数字版本比较：a>b 返 1，a<b 返 -1，相等返 0。
 *
 * 只服务"要不要提示、提示什么"。下载侧的权威比较是 electron-updater 自己那套
 * （它认 prerelease / build 号），所以这里故意不引 semver：一个 runtime 依赖都不
 * 想为了一行日志多加。缺省段按 0 补，非数字段按 0 读 —— 够用且不会抛。
 */
function compareVersions(a = "", b = "") {
  const nums = (v) => String(v).replace(/^v/, "").split(/[.\-+]/).map((x) => {
    const n = parseInt(x, 10);
    return Number.isNaN(n) ? 0 : n;
  });
  const left = nums(a);
  const right = nums(b);
  for (let i = 0; i < Math.max(left.length, right.length); i += 1) {
    const l = left[i] || 0;
    const r = right[i] || 0;
    if (l !== r) return l > r ? 1 : -1;
  }
  return 0;
}

/** 更新源是否真的配好了：看 builder 有没有落 app-update.yml。 */
function updateSourcePresent(resourcesPath) {
  if (!resourcesPath) return false;
  try {
    return fs.existsSync(path.join(resourcesPath, UPDATE_CONFIG_FILE));
  } catch {
    return false;
  }
}

/**
 * 拿到远端版本之后要做什么。
 *
 * `action`：none（不吭声）/ notify（提示用户自己去下）/ install（下载并重启安装）。
 * `hint` 由 decideMode 带进来 —— "该做什么"是形态决定的，这里只决定"说不说"。
 */
function planFor({ mode, currentVersion, latestVersion, hasFeed = false, hint = "" } = {}) {
  if (mode === "off") return { action: "none", why: "源码态不查更新" };
  if (mode !== "installed" && mode !== "notify") {
    return { action: "none", why: `未知形态 ${mode}` };
  }
  if (!hasFeed && !latestVersion) {
    return { action: "none", why: "没配更新源，跳过检查" };
  }
  if (!latestVersion) return { action: "none", why: "远端没给版本号" };
  if (compareVersions(latestVersion, currentVersion) <= 0) {
    return { action: "none", why: `已是最新（本地 ${currentVersion} / 远端 ${latestVersion}）` };
  }
  const head = `发现新版本 ${latestVersion}（当前 ${currentVersion}）。`;
  if (mode === "notify") {
    return {
      action: "notify",
      title: "发现新版本",
      message: head + hint,
      autoDownload: false,
      why: "只报信的形态不下载、不改写自己",
    };
  }
  return {
    action: "install",
    title: "正在更新",
    message: head + hint,
    autoDownload: true,
    why: "安装版自我更新",
  };
}

/**
 * 挂上 electron-updater。
 *
 * 整个函数是"尽力而为"：更新失败绝不能变成打不开程序。所以 require 放在函数里
 * （源码态没装这个包也不该炸），所有错误只写日志、一律吞掉。
 *
 * @returns {object|null} 起用了就返回 updater 实例（main.js 拿它调 checkForUpdates），
 *                        形态是 off 或包不在就返回 null。
 */
function attachUpdater({
  mode,
  currentVersion,
  hint = "",
  resourcesPath = process.resourcesPath,
  env = process.env,
  log = () => {},
  note = () => {},
  dialog = null,
  app = null,
  autoUpdater = null,
  shouldDialog = () => true,
  onEvent = () => {},
  prepareQuit = async () => {},
} = {}) {
  if (mode === "off") {
    log("更新检查：跳过（源码态）");
    return null;
  }

  let updater = autoUpdater;
  if (!updater) {
    // 懒加载：源码态不装 electron-updater 也要能跑起来
    try {
      updater = require("electron-updater").autoUpdater;
    } catch (error) {
      log("electron-updater 不可用，跳过更新检查：", error.message);
      return null;
    }
  }

  /**
   * 一次检查只有一个结局，所以每个结局都往统一日志落一行。
   * "为什么没提示我更新"是会被问到的问题，答案不该只活在已经关掉的控制台里。
   */
  const say = (level, ...args) => {
    const message = args.join(" ");
    log(...args);
    note(message, level);
  };
  const emit = (payload) => {
    try {
      onEvent({ mode, currentVersion, ...payload });
    } catch (error) {
      log("更新事件回调出错（忽略）：", error && error.message ? error.message : error);
    }
  };

  // 离线/自建源：指向放着 latest.yml 的地方，绕开 GitHub
  const feed = env[FEED_ENV] || "";
  if (feed) {
    updater.setFeedURL({ provider: "generic", url: feed });
    log(`更新源改用 ${FEED_ENV}：`, feed);
  }
  const hasSource = Boolean(feed) || updateSourcePresent(resourcesPath);

  // notify 形态连下载都不做：不占带宽，也不在解压目录里落半截文件
  updater.autoDownload = mode === "installed";
  updater.autoInstallOnAppQuit = false;

  const planOf = (info) => planFor({
    mode,
    currentVersion,
    latestVersion: info && info.version,
    hasFeed: hasSource,
    hint,
  });

  updater.on("checking-for-update", () => {
    log("检查更新中…");
    emit({ state: "checking" });
  });

  updater.on("update-available", (info) => {
    const p = planOf(info);
    if (p.action === "none") {
      say("info", "更新检查：", p.why);
      emit({
        state: "latest",
        version: (info && info.version) || currentVersion,
        message: p.why,
      });
      return;
    }
    say("info", `${p.title}：${p.message}`);
    // notify 形态必须把话说到人面前：他不点这个对话框就会一直用旧版，
    // 而旧版拉不到新格式的接口时，看起来就像程序坏了。
    if (dialog && p.action === "notify" && shouldDialog()) {
      dialog.showMessageBox({ type: "info", title: p.title, message: p.message, buttons: ["知道了"] });
    }
    emit({
      state: "available",
      version: (info && info.version) || "",
      action: p.action,
      title: p.title,
      message: p.message,
    });
  });

  updater.on("update-not-available", (info) => {
    const version = (info && info.version) || currentVersion;
    say("info", "已是最新版本：", version);
    emit({
      state: "latest",
      version,
      message: `已是最新版本 ${version}`,
    });
  });

  updater.on("update-downloaded", (info) => {
    const message = `新版本 ${(info && info.version) || ""} 已下载，重启后生效。`;
    say("info", "更新就绪：", message);
    emit({
      state: "downloaded",
      version: (info && info.version) || "",
      message,
    });
    if (!dialog || !app) return;
    dialog
      .showMessageBox({
        type: "question",
        title: "更新就绪",
        message,
        buttons: ["立即重启", "稍后"],
      })
      .then(async ({ response }) => {
        if (response !== 0) return;
        // 不能先 app.quit() 再定时 quitAndInstall：Electron 不会等这个定时器，
        // 进程退出后安装器可能根本不会启动。这里先把内核收干净，再让
        // electron-updater 自己走退出与安装流程。
        try {
          await prepareQuit();
        } catch (error) {
          log("重启更新前清理失败（仍继续安装）：", error && error.message ? error.message : error);
        }
        updater.quitAndInstall(false, true);
      })
      .catch((error) => log("更新对话框出错：", error.message));
  });

  updater.on("error", (error) => {
    // 更新出任何问题都只是"这次没升上"，不打扰用户、不影响使用 ——
    // 但必须在日志里留痕，否则"没提示"这件事连排查的人都看不到。
    const message = error && error.message ? error.message : String(error);
    say("warn", "更新检查失败（忽略）：", message);
    emit({ state: "error", message });
  });

  return updater;
}

module.exports = {
  FEED_ENV,
  UPDATE_CONFIG_FILE,
  decideMode,
  compareVersions,
  updateSourcePresent,
  planFor,
  attachUpdater,
};
