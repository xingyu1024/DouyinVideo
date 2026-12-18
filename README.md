# DouyinVideo

<p align="center">
  <img src="docs/images/ui-home.png" alt="DouyinVideo 主页" width="820">
</p>

<p align="center">
  <a href="https://github.com/xingyu1024/DouyinVideo/actions/workflows/tests.yml"><img src="https://github.com/xingyu1024/DouyinVideo/actions/workflows/tests.yml/badge.svg" alt="CI"></a>
  <a href="https://github.com/xingyu1024/DouyinVideo/releases/latest"><img src="https://img.shields.io/github/v/release/xingyu1024/DouyinVideo" alt="Release"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License"></a>
  <img src="https://img.shields.io/badge/python-%E2%89%A53.11-3776AB?logo=python&logoColor=white" alt="Python >= 3.11">
  <img src="https://img.shields.io/badge/platform-Windows-0078D4" alt="Platform Windows">
</p>

DouyinVideo 是一个抖音作品下载器，采用 **Python 内核 + Electron / Vue 3 桌面外壳**，同时提供图形界面、终端交互菜单和命令行入口。

支持按用户主页、合集、喜欢、收藏、单条作品与下载清单批量采集，自动去重、断点续传与失败重试；配置、登录态和下载记录统一保存在单个 SQLite 数据库中，不依赖任何外部服务。

## 功能特性

- **多种采集方式**：主页作品、作品合集、单条作品、喜欢列表、收藏列表与批量下载清单。
- **图形界面**：Electron 无边框窗口 + Vue 3 / Naive UI / Tailwind CSS v4，内置浏览器完成扫码登录与页面采集，无需另装浏览器。
- **命令行与交互菜单**：`python main.py` 提供交互菜单，也可直接用子命令运行采集与配置管理。
- **本地数据管理**：媒体库按视频 / 图集分类预览，下载记录支持任务历史、作品明细、断点续传与按主播筛选。
- **主页清单**：集中管理已建档作者，支持批量采集、检测更新、启停、改名与目录同步。
- **文件名模板**：6 项模板自由组合作者、描述、作品 ID 等占位符，改名不移动已下载文件。
- **健壮下载**：多线程下载池、`.part` 临时文件原子落盘、指数退避重试、CDN 节点轮换与传输截断校验。
- **本地优先**：所有设置与记录存于 SQLite（WAL 模式），日志与下载产物落在可配置的数据根目录。
- **桌面集成**：深色 / 浅色主题、系统托盘、单实例锁、自动更新（安装版）与 portable 便携版。
- **可维护的工程结构**：六边形分层（`core/` 零外部依赖）、完整自动化测试、Windows 打包与 GitHub Actions 发布流程。

## 界面预览

| 主页 | 媒体库 |
| :---: | :---: |
| <img src="docs/images/ui-home.png" alt="主页" width="420"> | <img src="docs/images/ui-media.png" alt="媒体库" width="420"> |
| **主页清单** | **下载记录** |
| <img src="docs/images/ui-authors.png" alt="主页清单" width="420"> | <img src="docs/images/ui-records.png" alt="下载记录" width="420"> |

更多界面截图（设置、弹窗、预览、浅色主题等）见 [`docs/images/`](docs/images/)。

## 快速开始

### 下载安装

前往 [GitHub Releases](https://github.com/xingyu1024/DouyinVideo/releases) 下载最新 Windows 版本：

| 产物 | 说明 |
|---|---|
| `DouyinVideo-Setup-<版本>.exe` | NSIS 安装版，支持自动更新；数据保存在 `%APPDATA%\DouyinVideo` |
| `DouyinVideo-<版本>-portable.zip` | 便携版，解压即用；数据保存在程序目录的 `data\` 下 |

首次启动后，在主页粘贴抖音分享链接或主页链接，按界面提示在内置浏览器中完成扫码登录。登录态（Cookie）只保存在本地 SQLite 数据库中。

### 从源码运行

环境要求：

- **Windows 10 / 11**（图形界面与打包产物面向 Windows；命令行内核为 Python 实现）
- **Python ≥ 3.11**，依赖由 [uv](https://docs.astral.sh/uv/) 管理
- **Node.js ≥ 20**（打包流程需 ≥ 20.19 或 ≥ 22.12）与 **yarn 4.18.1**（由 corepack 按 `ui/package.json` 的 `packageManager` 提供）

```bash
git clone https://github.com/xingyu1024/DouyinVideo.git
cd DouyinVideo
uv sync

cd ui
corepack enable
corepack prepare yarn@4.18.1 --activate
yarn install
yarn start
```

`yarn start` 会先执行 `vite build` 构建前端，再启动 Electron 外壳；外壳会自动拉起 Python 内核进程，无需单独启动服务。

> 如果 Electron 窗口无法打开或静默退出，请检查环境变量 `ELECTRON_RUN_AS_NODE` 是否被注入。清除后重试：
>
> ```powershell
> $Env:ELECTRON_RUN_AS_NODE = ""     # PowerShell
> ```
>
> ```bash
> unset ELECTRON_RUN_AS_NODE          # Git Bash
> ```

### 命令行

```bash
uv run python main.py                                   # 交互菜单
uv run python main.py home --url "https://v.douyin.com/xxxxx/"
uv run python main.py like --url "https://v.douyin.com/xxxxx/"
uv run python main.py collection --url "https://www.douyin.com/collection/xxx"
uv run python main.py favorite                          # 自己的收藏
uv run python main.py batch --threads 8                 # 按下载清单批量下载
uv run python main.py show                              # 查看全部设置
uv run python main.py set thread_count 8                # 持久化修改设置
uv run python main.py authors                           # 查看主页档案
uv run python main.py logs errors                       # 查看最近一次运行日志中的错误
```

- `--url` 可以直接粘贴整段分享文案，程序会自动提取链接；不加引号也可以，参数会被自动拼回。
- 命令行模式会启动本地浏览器窗口（依次回退：项目内 `browsers/` → 系统 Edge / Chrome → Playwright 浏览器目录）。
- 根目录 `main.py` 只是薄启动器，等价于 `python app/main.py ...`。

## 使用说明

### 界面页面

| 页面 | 作用 |
|---|---|
| **主页** | 粘贴链接发起采集，或使用「我的主页 / 喜欢 / 收藏」等快捷入口 |
| **媒体库** | 按视频 / 图集浏览已下载作品，支持封面缩略图与弹窗预览 |
| **主页清单** | 管理已建档作者，批量采集、检测更新、启停与改名 |
| **下载记录** | 查看任务历史与作品明细，支持筛选、排序、删除与继续下载 |
| **设置** | 下载内容、采集策略、并发与网络、路径与浏览器、日志、文件名模板、外观、数据与诊断 |

### 下载内容与落盘位置

| 任务类型 | 输入 | 默认落盘目录（相对数据根） |
|---|---|---|
| 主页作品 | 用户主页链接 / 分享文案 | `video/主页/<作者>` |
| 作品合集 | 合集链接 | `video/合集/<作者>/<合集名>` |
| 单条作品 | 单条作品链接 | 按作者目录归档 |
| 喜欢 / 收藏 | 主页链接或当前账号 | `video/喜欢`、`video/收藏` |
| 批量下载 | 配置库中的下载清单 | 各条目对应目录 |

### 数据与配置

- **配置数据库**：`config/config.db`（SQLite，WAL 模式，schema v4），保存设置、Cookie、下载清单、作者档案、下载记录与任务历史。
- **日志**：默认位于 `video/Log/`，每次运行生成独立日志并按天汇总；保留天数由 `log_keep_days` 设置。
- **数据根**：
  - 源码运行：默认为仓库根目录；
  - 安装版：`%APPDATA%\DouyinVideo`；
  - 便携版：程序目录下的 `data\`（由目录内的 `PORTABLE` 标记决定）；
  - 任意形态均可用环境变量 `DY_DATA_ROOT` 覆盖。

> `config/config.db` 包含明文登录 Cookie，已被 `.gitignore` 忽略。请勿提交、分享或公开该文件；备份请使用程序内提供的数据库备份接口，不要直接复制 WAL 模式下的数据库文件。

## 项目结构

```text
.
├── app/                入口与装配层：CLI、内核进程入口、HTTP/SSE API、依赖容器
├── core/               核心层：领域模型、端口、下载池、采集服务、SQLite 存储（零外部 IO 依赖）
├── adapters/           适配器层：Playwright 浏览器、requests 下载器、文件日志、终端输出
├── ui/                 Electron 外壳 + Vue 3 界面
│   ├── electron/       主进程、预加载桥、内核启动、数据根判定、自动更新
│   └── src/            Vue 页面、组件、状态管理、主题令牌与样式
├── tests/              自动化测试套件（内核、接口、界面与出包契约）
├── tools/              诊断、维护与数据导出命令行工具
├── packaging/          PyInstaller 内核冻结与 electron-builder 出包脚本
├── docs/               项目文档（入口：docs/README.md）
├── .github/workflows/  GitHub Actions：测试、构建与 Release 发布
├── main.py             命令行薄启动器
├── pyproject.toml      Python 项目与依赖声明
└── uv.lock             Python 依赖锁文件
```

架构细节见 [docs/architecture.md](docs/architecture.md)，数据层说明见 [docs/data-layer.md](docs/data-layer.md)，界面约定见 [docs/ui.md](docs/ui.md) 与 [docs/design-system.md](docs/design-system.md)。

## 开发与测试

```bash
# Python 依赖同步
uv sync

# 运行测试（CI 口径：跳过需要图形环境的 Electron 套件）
uv run python tests/run_tests.py --skip-electron

# 本机全量（含真实启动 Electron 的端到端套件）
.venv/Scripts/python.exe tests/run_tests.py
```

- 测试套件清单、各套件说明、沙箱运行方式与 e2e 注意事项见 [docs/testing.md](docs/testing.md)。
- 界面热更新开发：两个终端分别运行 `cd ui && yarn dev:vite` 与 `cd ui && yarn start:dev`。
- 修改界面后按 [docs/testing.md](docs/testing.md) 的「改界面后四步验证」执行构建、截图探针与测试。
- 更多排查工具（下载诊断、CDP 诊断、配置/日志 CLI、路径修复等）见 [docs/operations.md](docs/operations.md)。

### 构建与发布

推送与 `pyproject.toml` 版本一致的 `v<版本>` tag 时，GitHub Actions 会运行回归测试、冻结 Python 内核、构建 NSIS 安装包与便携版 zip，并发布到 GitHub Releases。手动触发 workflow 只出包、不发布 Release。详细流程、签名闸门与产物说明见 [docs/ci-release.md](docs/ci-release.md)。

## 文档

完整文档入口见 [docs/README.md](docs/README.md)。

| 文档 | 内容 |
|---|---|
| [docs/architecture.md](docs/architecture.md) | 分层、端口契约、进程与线程模型、UI ↔ 内核接口 |
| [docs/data-layer.md](docs/data-layer.md) | 表职责、计数与去重口径、文件名模板、设置项、schema 版本史 |
| [docs/database.md](docs/database.md) | 自动生成的数据库结构说明 |
| [docs/ui.md](docs/ui.md) | Electron + Vue 工程结构、五页信息架构、内嵌浏览器与测试锚点 |
| [docs/design-system.md](docs/design-system.md) | 设计系统：材质、颜色语义、排版、动效预算 |
| [docs/operations.md](docs/operations.md) | 运行方式、日志、下载失败排查、诊断工具与启动失败速查 |
| [docs/testing.md](docs/testing.md) | 测试套件清单、运行方式与界面验证流程 |
| [docs/ci-release.md](docs/ci-release.md) | GitHub Actions、出包流程与签名闸门 |
| [docs/decisions.md](docs/decisions.md) | 关键取舍及其原因 |
| [docs/pitfalls.md](docs/pitfalls.md) | 事故案例：现象、根因与修复 |

## 贡献

欢迎提交 Issue 与 Pull Request。参与开发前请阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 免责声明

本项目仅供个人学习、研究与技术交流使用。请遵守所在地区法律法规及平台服务条款，尊重创作者权益；请勿将下载内容用于商业用途或二次分发。因使用本项目产生的任何后果由使用者自行承担。

## 许可证

本项目基于 [MIT License](LICENSE) 开源。
