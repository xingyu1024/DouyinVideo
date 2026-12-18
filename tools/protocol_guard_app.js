/**
 * 协议守卫的测试用主进程（不是产品代码）。
 *
 * 只做一件事：加载一个会主动尝试跳自定义协议的页面，把「有没有被拦住」
 * 以 `RESULT {...}` 的形式打到 stdout，交给 tests/test_protocol_guard.py 断言。
 *
 * 用法：electron tools/protocol_guard_app.js <url>
 */

const { app, BrowserWindow } = require("electron");
const path = require("node:path");

// 直接引用产品代码里的守卫，确保测的就是真实实现
const { guardWebContents } = require(
  path.join(__dirname, "..", "ui", "electron", "security.js")
);
const { isolateWindowsCwd } = require(
  path.join(__dirname, "..", "ui", "electron", "runtime-cwd.js")
);

// 与产品主进程一致，必须在 BrowserWindow 创建前改。
isolateWindowsCwd();

const targetUrl = process.argv[process.argv.length - 1];
const blocked = [];

app.disableHardwareAcceleration();
app.commandLine.appendSwitch("disable-gpu");
app.commandLine.appendSwitch("no-sandbox");
app.commandLine.appendSwitch("no-proxy-server");   // 探测的是本机端口，别走代理

app.whenReady().then(async () => {
  const win = new BrowserWindow({
    show: false,
    width: 800,
    height: 600,
    webPreferences: {
      // 与产品窗口一致；只加命令行开关、但仍让窗口启用拼写时，
      // Chromium 仍会初始化拼写服务并落空目录。
      spellcheck: false,
    },
  });
  guardWebContents(win.webContents, {
    label: "probe",
    onBlocked: (url, kind) => blocked.push({ url, kind }),
  });

  try {
    await win.loadURL(targetUrl);
  } catch (error) {
    console.log("LOAD-ERROR", String(error).slice(0, 200));
  }

  // 留出时间让页面里的脚本发起那两次跳转
  setTimeout(() => {
    console.log(
      "RESULT " + JSON.stringify({ finalUrl: win.webContents.getURL(), blocked })
    );
    app.exit(0);
  }, 2600);
});
