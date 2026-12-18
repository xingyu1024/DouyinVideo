# ui — Electron 外壳 + Vue 3 界面

> 界面的约定与理由写在 [docs/ui.md](../docs/ui.md) 与 [docs/design-system.md](../docs/design-system.md)；
> 本文件只保留本地目录速查与常用命令。依赖用 **yarn 4.18.1** 管理（只保留 `yarn.lock`）。

```text
ui/
├── electron/
│   ├── main.js          主进程：查找 Python、启动/停止内核、窗口、内嵌浏览器视图（WebContentsView）、Cookie 桥
│   ├── preload.js       渲染进程桥：只暴露 info / setBrowserBounds / setBrowserVisible / windowControl
│   ├── security.js      拦截外部协议（douyin:// / snssdk1128:// 等），避免触发 Microsoft Store
│   ├── kernel-launch.js 内核启动参数拼装（源码态 / 打包态）
│   ├── data-root.js     数据根判定（安装版 / portable / DY_DATA_ROOT）
│   ├── runtime-cwd.js   运行目录处理
│   ├── updater.js       自动更新判定与下载
│   └── resources/       应用图标 icon.ico
├── src/
│   ├── App.vue
│   ├── api.js           内核客户端：HTTP 控制面 + SSE 数据流
│   ├── layouts/         AppShell（导航 + 状态栏 + toast）
│   ├── views/           HomeView / MediaView / AuthorListView / RecordsView / SettingsView
│   ├── components/      MediaGrid / MediaPreview / TaskBar / TaskDetailDrawer / BrowserDock /
│   │                    AuthorEditDialog / AuthorDetailDrawer / QueueHint / UpdateDialog / ...
│   │   └── inspira/     本地实现的视觉组件（零运行时依赖）
│   ├── stores/          data / http / session / task / ui / update
│   ├── router/          hash 路由（五页）
│   ├── utils/           format / recognize / errors / desktop / browser-view / media / thumbCache / thumbQueue
│   ├── theme/           tokens.js → apply.js → naive.js（令牌单一来源，业务代码零色值字面量）
│   └── styles/          index.css（Tailwind v4，只引 theme + utilities，不引 preflight）
├── dist/                构建产物（由内核托管在 http://127.0.0.1:<port>/）
├── electron-builder.yml 打包配置
└── package.json         yarn 依赖与脚本
```

## 运行

```bash
cd ui
corepack enable
corepack prepare yarn@4.18.1 --activate
yarn install               # 首次；Electron 二进制下载慢时先设
                           # ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/
yarn start                 # 自动 vite build 后启动 Electron 外壳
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
cd ..
.venv/Scripts/python.exe tools/ui_probe.py          # 五页 + 交互态截图，顺带报控制台错误
.venv/Scripts/python.exe tests/test_ui_style.py     # 样式守卫（禁止硬编码色值）
.venv/Scripts/python.exe tests/test_ui_e2e.py       # 端到端（真起 Electron）
```

## 与内核的关系

- Electron 启动时把 Python 内核（`app/server.py`）作为子进程拉起，命令行只传
  `--token-stdin` 开关，随机 token **经 stdin 管道发一行**，再从 stdout 的
  `READY http://127.0.0.1:<port>` 行拿到端口。
- 界面拿 token 的唯一通道是 IPC `app:info`，它按 `senderFrame` 校验来源：只有外壳自己
  那页（生产态与内核同源、开发态是 vite）拿得到，其余回空令牌。
- 同一个数据根只允许一个实例（`requestSingleInstanceLock` 在 `userData` 指向数据根之后调用）；
  退出走 `before-quit` 单一路径，最后一次登录态同步与内核收尾完成后才放行。
- 界面所有请求带 `X-Auth-Token`；只有 SSE 与 `/api/media` 另外接受 `?token=`
  （`EventSource` 和 `<img>` / `<video>` 的 src 带不了自定义头）。
- 窗口内有一块原生 `WebContentsView` 作为内嵌浏览器，位置由 Vue 通过
  `desktopAPI.setBrowserBounds()` 上报；折叠时挪成窗口内 1×1 像素而不是隐藏，
  避免 Chromium 节流定时器导致抖音滚动懒加载停滞。
- Python 侧通过 `--remote-debugging-port` 接管这块视图（`/api/browser/attach`）。

## 常见问题

1. **Electron 以纯 Node 启动**：环境里有 `ELECTRON_RUN_AS_NODE` 时，Electron 会静默退化成
   纯 Node，报错停在 `app.on(...)`。清除该变量后再启动。
2. **GPU 进程崩溃**：`main.js` 默认开启硬件加速（4K HEVC 预览需要平台硬解）。
   无可用 GPU 的环境可设 `DY_GPU_OFF=1` 退回禁用硬件加速模式。
3. **`yarn start` 前想跳过构建**：`dist` 已是最新时可用 `yarn start --ignore-scripts`。
