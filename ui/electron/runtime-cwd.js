/**
 * Windows 下隔离 Electron 进程的工作目录。
 *
 * Chromium 的拼写服务会在窗口初始化时按进程 CWD 落下
 * `Microsoft\Spelling\neutral`。实测即使关闭窗口拼写、再加各种
 * spellcheck 命令行开关，完整外壳里仍可能创建这棵空树；把 CWD 锚到系统
 * 临时目录后，残留最多只会落在临时目录，不会污染源码仓库或用户目录。
 */

const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");

const RUNTIME_DIR_NAME = "douyin-video-runtime";

function isolateWindowsCwd() {
  if (process.platform !== "win32") return process.cwd();
  const runtimeDir = path.join(os.tmpdir(), RUNTIME_DIR_NAME);
  fs.mkdirSync(runtimeDir, { recursive: true });
  process.chdir(runtimeDir);
  return runtimeDir;
}

module.exports = { isolateWindowsCwd, RUNTIME_DIR_NAME };
