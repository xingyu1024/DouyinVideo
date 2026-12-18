"use strict";

/**
 * 数据根怎么选（打包设计稿 M2c）。
 *
 * 两种产物共用同一份载荷，只差一个 `PORTABLE` 标记文件，所以"数据跟谁走"这件事
 * 用标记判定，不用"exe 目录可写"判定——NSIS 默认装在
 * `%LOCALAPPDATA%\Programs\DouyinVideo`，那本来就是用户自己拥有的可写目录，
 * 光靠可写性会把安装版也判成 portable，卸载时连配置和下载产物一起删掉。
 *
 * 判定一次定终身：`main.js` 在 app ready 之前调一次，结果同时喂给
 * `app.setPath('userData')` 和内核的 `DY_DATA_ROOT`，同一次运行内不许变。
 *
 * `decide()` 是纯函数（探测结果由参数注入），所以它的分支在
 * `tests/test_data_root.py` 里逐条可测，不必真的造一个只读目录。
 */

const fs = require("node:fs");
const path = require("node:path");

/** Electron 的应用名：决定默认 userData 目录，必须与产品名保持稳定。 */
const APP_NAME = "DouyinVideo";
/** 旧包名写进 package.json 时留下的默认 userData 目录名。 */
const LEGACY_APP_NAME = "douyin-downloader-ui";
/** portable 标记文件名。electron-builder 只在 zip 那一步放它。 */
const MARKER_FILE = "PORTABLE";
/** portable 版数据根相对 exe 的名字。 */
const DATA_SUBDIR = "data";

/** exe 旁边有没有 portable 标记。 */
function markerPresent(exeDir) {
  try {
    return fs.existsSync(path.join(exeDir, MARKER_FILE));
  } catch {
    return false;      // 目录本身读不了：按没有标记处理，走更安全的用户目录
  }
}

/** 真造一个临时子目录再删掉。只看 existsSync / 权限位是不够的：NTFS 上它们会骗人。 */
function canWrite(dir) {
  const probe = path.join(dir, `.write-test-${process.pid}-${Date.now()}`);
  try {
    fs.mkdirSync(probe);
    return true;
  } catch {
    return false;
  } finally {
    try {
      fs.rmdirSync(probe);
    } catch {
      /* 没建成也没什么可删的 */
    }
  }
}

/**
 * 数据根判定的全部四种走法。
 *
 * @returns {{root: string, source: string, why: string, warn?: boolean}}
 *   `root` 为空串表示"别注入，让内核自己按仓库根解析"（开发态）。
 */
function decide({ isPackaged, exeDir, userDataDir, marker, writable }) {
  if (!isPackaged) {
    return {
      root: "",
      source: "dev",
      why: "开发态：不注入数据根，内核按仓库根解析",
    };
  }
  if (!marker) {
    return {
      root: userDataDir,
      source: "installed",
      why: `安装版：数据跟用户目录走（${userDataDir}）`,
    };
  }
  if (writable) {
    return {
      root: path.join(exeDir, DATA_SUBDIR),
      source: "portable",
      why: `portable：整份解压目录自己就是数据根（${DATA_SUBDIR}/）`,
    };
  }
  return {
    root: userDataDir,
    source: "fallback",
    warn: true,
    why: `portable 标记在，但 ${exeDir} 不可写 —— 回落用户目录（${userDataDir}）`,
  };
}

/** 带上真实文件系统探测的完整入口。 */
function resolveDataRoot({ isPackaged, exeDir, userDataDir }) {
  if (!isPackaged) return decide({ isPackaged: false, exeDir, userDataDir });
  const marker = markerPresent(exeDir);
  return decide({
    isPackaged: true,
    exeDir,
    userDataDir,
    marker,
    writable: marker ? canWrite(exeDir) : false,
  });
}

/**
 * 把旧包名留下的用户目录搬到稳定应用名目录。
 *
 * 只在旧目录存在、目标目录不存在时搬；目标已存在时继续使用旧目录，避免目标
 * 恰好只是空壳时把旧配置和登录分区甩掉。任何失败都保留旧路径继续运行，不让
 * 一个目录迁移把程序启动拦死。`renameSync` / `existsSync` 可注入，便于用假
 * 文件系统覆盖成功、目标已存在、失败三条分支。
 */
function migrateLegacyUserData({
  legacyDir,
  targetDir,
  existsSync = fs.existsSync,
  renameSync = fs.renameSync,
} = {}) {
  if (!legacyDir || !targetDir || path.resolve(legacyDir) === path.resolve(targetDir)) {
    return { root: targetDir, migrated: false, reason: "same" };
  }
  if (!existsSync(legacyDir)) {
    return { root: targetDir, migrated: false, reason: "no-legacy" };
  }
  if (existsSync(targetDir)) {
    return {
      root: legacyDir,
      migrated: false,
      reason: "target-exists",
      conflict: true,
    };
  }
  try {
    renameSync(legacyDir, targetDir);
    return { root: targetDir, migrated: true, reason: "migrated" };
  } catch (error) {
    return {
      root: legacyDir,
      migrated: false,
      reason: "failed",
      error: error && error.message ? error.message : String(error),
    };
  }
}

module.exports = {
  APP_NAME,
  LEGACY_APP_NAME,
  MARKER_FILE,
  DATA_SUBDIR,
  markerPresent,
  canWrite,
  decide,
  resolveDataRoot,
  migrateLegacyUserData,
};
