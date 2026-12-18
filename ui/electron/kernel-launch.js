/**
 * 内核启动计划：源码态用 `python app/server.py`，打包态用冻结 exe。
 *
 * 拆成独立模块的原因和 data-root.js 一样——`main.js` 里的这段逻辑必须能
 * 在"没有真包"的情况下被验证。打包分支只有在 electron-builder 出完包才走得到，
 * 而它一旦写错就是"双击没反应"，所以判据做成纯函数、只查文件是否存在，
 * 由 `tests/test_kernel_launch.py` 直接喂参数覆盖。
 *
 * 两条路的差别只有三处：解释器/可执行文件、`server.py` 那条位置参数、
 * 以及前端静态目录从哪来。协议（`--port/--token-stdin/--cdp-port` + READY 行）
 * 完全一致。令牌**不在 argv 里**：argv 同机任何进程都能枚举，所以外壳生成之后
 * 从 stdin 递给内核，本模块也就没有理由再见到它。
 */

const fs = require("node:fs");
const path = require("node:path");

const KERNEL_DIR_NAME = "kernel";
const KERNEL_EXE_NAME = "douyin-kernel.exe";
/** 打包态前端目录：由 electron-builder 的 extraResources 解到 resources 下。 */
const UI_DIST_DIR_NAME = "ui-dist";

/**
 * 纯函数：只根据传入的路径与开关拼出启动计划，不碰 app、不 spawn。
 *
 * `devMode` 下不传 `--static`（界面由 vite 提供），与改造前的行为一致；
 * 打包态若前端目录不存在，宁可让窗口报"界面尚未就绪"，也不要把一个
 * 不存在的目录喂给内核——那会让内核的静态服务在每次请求上抛错。
 */
function buildPlan({
  isPackaged,
  resourcesPath = "",
  projectRoot = "",
  uiDist = "",
  devMode = false,
  cdpPort = 0,
  kernelExe = "",
} = {}) {
  const args = ["--port", "0", "--token-stdin", "--cdp-port", String(cdpPort)];

  if (isPackaged) {
    const exe = kernelExe || path.join(resourcesPath, KERNEL_DIR_NAME, KERNEL_EXE_NAME);
    const staticDir = uiDist || path.join(resourcesPath, UI_DIST_DIR_NAME);
    const plan = {
      command: exe,
      // 冻结 exe 没有"脚本路径"这个位置参数
      args,
      staticDir: fs.existsSync(staticDir) ? staticDir : "",
      source: "packaged",
      why: `冻结内核 ${exe}`,
    };
    return plan;
  }

  const staticDir = devMode ? "" : uiDist || path.join(projectRoot, "ui", "dist");
  return {
    command: "",   // 解释器由 main.js 的 findPython() 决定，计划里只留脚本路径
    script: path.join(projectRoot, "app", "server.py"),
    args,
    staticDir: fs.existsSync(staticDir) ? staticDir : "",
    source: "source",
    why: `源码态 ${path.join(projectRoot, "app", "server.py")}`,
  };
}

/** 拼最终 argv：静态目录存在才追加，顺序与历史保持一致（位置参数在最前）。 */
function buildArgs(plan) {
  const args = plan.script ? [plan.script, ...plan.args] : [...plan.args];
  if (plan.staticDir) args.push("--static", plan.staticDir);
  return args;
}

module.exports = { buildPlan, buildArgs, KERNEL_DIR_NAME, KERNEL_EXE_NAME, UI_DIST_DIR_NAME };
