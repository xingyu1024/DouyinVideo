# ui — Electron 外壳 + Vue 界面

> 界面的**约定与理由**写在 [docs/界面.md](../docs/界面.md)（四页信息架构、设计令牌三边同源、
> 布局铁律、内嵌浏览器与 Cookie 桥、测试锚点）；本文件只留本地的目录速查与命令。
> 依赖用 **yarn** 管理（只保留 `yarn.lock`）。

```
ui/
├── electron/
│   ├── main.js       主进程：找 Python、启动/停止内核、窗口、内嵌浏览器视图（WebContentsView）、Cookie 桥
│   ├── preload.js    渲染进程桥：只暴露 info / setBrowserBounds / setBrowserVisible
│   └── security.js   拦外部协议（douyin:// / snssdk1128://），否则 Windows 弹 Microsoft Store
├── src/
│   ├── App.vue
│   ├── api.js        内核客户端：HTTP 控制面 + SSE 数据流
│   ├── layouts/      AppShell（导航 4 项 + 状态栏 + toast）
│   ├── components/   AppIcon / NProviderBridge / TaskBar / TaskDetailDrawer / TaskDetailPanels /
│   │                 BrowserDock / AuthorEditDialog / LogStream / MediaPreview / Pager
│   ├── views/        HomeView / AuthorListView / RecordsView / SettingsView
│   ├── stores/       data / http / session / task / ui
│   ├── utils/        format / recognize / errors / desktop / browser-view
│   ├── theme/        tokens.js → apply.js → naive.js（令牌单一来源，业务代码零色值字面量）
│   └── styles/       index.css（Tailwind v4，只引 theme + utilities，不引 preflight）
└── dist/             构建产物（由内核托管在 http://127.0.0.1:<port>/）
```

## 运行

```bash
cd ui
yarn install               # 首次；Electron 二进制下载慢时先设
                           # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start                 # 自动构建界面并启动
```

开发模式（界面热更新）：

```bash
cd ui
yarn dev:vite              # 终端 1：vite dev server（127.0.0.1:5173）
yarn start:dev             # 终端 2：Electron 以 DY_DEV=1 启动
```

## 改完界面后的固定动作

```bash
cd ui && yarn build
../.venv/Scripts/python.exe ../tools/ui_probe.py      # 四页 + 8 张交互态截图，顺带报控制台错误
../.venv/Scripts/python.exe ../tools/test_ui_style.py # 样式守卫（禁止硬编码色值）
../.venv/Scripts/python.exe ../tools/test_ui_e2e.py   # 端到端
```

## 与内核的关系

- Electron 启动时把 Python 内核（`app/server.py`）作为子进程拉起，命令行只传
  `--token-stdin` 这个开关，随机 token **经 stdin 管道发一行**（argv 同机任何进程都能
  枚举，令牌不该待在那儿），再从 stdout 的 `READY http://127.0.0.1:<port>` 行拿到端口；
- 界面拿 token 的唯一通道是 IPC `app:info`，它按 `senderFrame` 认来源：只有外壳自己
  那页（生产态与内核同源、开发态是 vite）拿得到，其余回空令牌（docs/界面.md §1）；
- 同一个数据根只许一个实例（`requestSingleInstanceLock` 排在 `userData` 指向数据根
  之后，所以不同 `DY_DATA_ROOT` 的两份能并存）；退出走 `before-quit` 一条流程，
  最后一次登录态同步与内核收尾 await 完才放行；
- 界面所有请求带 `X-Auth-Token`；只有 SSE 与 `/api/media` 另外认 `?token=`
  （`EventSource` 和 `<img>` / `<video>` 的 src 带不了自定义头，其余接口不摊进 URL）；
- 窗口内有一块原生 `WebContentsView` 作为内嵌浏览器，位置由 Vue 通过
  `desktopAPI.setBrowserBounds()` 上报；折叠时挪成窗口内 1×1 像素（**不能 `hide()`**，
  隐藏会让 Chromium 节流定时器，抖音滚动懒加载会卡在第一批）；
- Python 侧通过 `--remote-debugging-port` 接管这块视图（`/api/browser/attach`）。

## 容易踩的坑（都是实测踩过的）

1. **Electron 以纯 Node 启动**：环境里有 `ELECTRON_RUN_AS_NODE` 时，`electron.cmd`
   会静默变成 Node 解释器，报错停在 `app.on(...)` 的 `Cannot read properties of undefined`。
   `main.js` 顶部会先检测并打印原因，自己起用 `unset ELECTRON_RUN_AS_NODE && yarn start`。
2. **GPU 进程崩溃**：main.js **默认开着硬件加速**（4K HEVC 才走得通平台硬解，见决策记录 D125）。
   无可用 GPU 的环境（远程桌面 / 沙箱 / CI）里 Chromium GPU 子进程会以 `0x80000003` 拖死主进程，
   这时显式设 `DY_GPU_OFF=1` 退回老行为（`disableHardwareAcceleration()` + `--disable-gpu`
   + `--disable-software-rasterizer`）；代价是那台机器上 4K HEVC 预览还是黑框。
   测试外壳 `tools/suites/ui_e2e/harness.py` 就是靠这一枚开关把老稳定性契约钉住的。
3. **沙箱会拦批量删除**：`yarn install` 的清理阶段（>50 个文件）与 `vite` 清空 `dist`
   都可能被 WorkBuddy 的删除守卫拦下。`dist` 已最新时用 `yarn start --ignore-scripts`
   跳过 prestart 的构建。
