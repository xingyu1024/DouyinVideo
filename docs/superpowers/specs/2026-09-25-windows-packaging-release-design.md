# Windows 打包 / 发布方案（设计稿）

> **性质**：前瞻规划，不是现役手册。实现落地后，"怎么打包"并入 `docs/运行与排查.md`，
> 本稿归档或退 `history/`。在此之前它是"准备这么做"的单一事实源。
> 日期：2026-09-25　**状态：方案已修订（r2，浏览器改为复用 Electron 自带 Chromium）**
>
> **r2 修订把 M1 的决胜点换掉了**：旧 M1 验的是"冻结内核自己拉起 Playwright Chromium"，
> 而新方案根本不走那条路。因此本稿把验证状态全部重置后**逐项重跑**：
> M1（收窄版）、M2a 冻结态落点、**M3-0 CDP 接管**已于 2026-09-25 验通过，
> M2b / M2c 同日落地（代码 + `tools/test_save_root.py` 30 项 + `tools/test_data_root.py` 37 项），
> **M3 主体同日验通过**（真外壳 + 冻结内核：85/85 界面端到端 + 17 项采集下载探针），
> **M4 同日在本机出包验通过**（一键脚本跑通，真 portable 包 27/27：载荷布局、packaged 分支、
> 前端从 `resources/ui-dist` 喂、数据根落包内且 `%APPDATA%` 分毫未动）——
> 新方案的生死题已落定，**剩下的是 M5 实发与干净 VM 复测，不再是可行性问题**。
> 旧实测数字保留在 §11 留档，标明适用条件。

## 1. 目标与范围

把这个"Electron 外壳 + 独立 Python 内核"的桌面工具，做成**普通 Windows 用户双击即装即用**
的产物，并建立可迭代的发布 / 自动更新通道。

- 交付对象：**公开分发**（目标机不预装 Python / Node / 任何依赖）
- 平台：**仅 Windows**（x64；ARM64 暂不）
- 交付形态：**两种并行**——NSIS 安装程序（走自动更新）+ 免安装 portable 目录 zip（拷走即用）
- 内核交付：**PyInstaller 冻结成 exe**
- 浏览器：**复用 Electron 自带的 Chromium**，经 CDP 接管；**不额外打包 Playwright Chromium**
- 签名：**暂不签**（内测阶段，先吃 SmartScreen 蓝条）
- 更新 / 托管：**GitHub Releases** + electron-updater

## 2. 决策汇总

| 维度 | 选择 | 理由 / 代价 |
|---|---|---|
| 内核冻结 | PyInstaller **onedir**（非 onefile） | onefile 每次启动解压到 temp（慢数秒）+ 更易被杀软误报；onedir 启动快、误报低、隐藏导入可控。代价：产物是一个目录而非单文件 |
| **浏览器** | **不打包 Playwright Chromium，用 Electron 自带的那一个**（r2 改动） | 打包态内核**永远**由外壳传 `--cdp-port` 走 `connect_over_cdp` 接管，`_launch_own()` 与 `find_chromium()` 是不可达代码——那 390MB 纯属死重。**代价：Electron 的 Chromium 成为唯一浏览器依赖，且接管失败没有兜底**（详见 §7） |
| Playwright 本体 | **保留**（`--collect-all playwright` 照旧） | 删掉浏览器不等于删掉 Playwright：`connect_over_cdp` 仍要它的 node driver。`.venv/.../playwright` 实测 **103MB**，是冻结内核 131MB 的主要构成。想再省只能换成裸 CDP 客户端，属另一期工程（§9） |
| Portable 形态 | **`dir` 产物压成 zip**，不用 electron-builder 的 `portable` 单文件 target | 单文件 portable 每次启动把整个应用自解压到 `%TEMP%`，**与上面否决 onefile 的理由完全冲突**。代价：portable 是"一个文件夹"而非"一个 exe" |
| Portable 数据位置 | 优先 exe 旁边的 `data\`，**目录不可写则回落 `%APPDATA%`** | 保留便携版"配置跟着走"的预期，同时不至于被丢进 `Program Files` 就跑不起来。判定在外壳做，内核仍只认 `DY_DATA_ROOT` 一条缝 |
| 数据目录 | 迁到 `%APPDATA%\DouyinVideo\`（安装版） | 只读安装目录写不进 cookie 库，硬约束 |
| 签名 | 暂不做 | 零成本内测；正式对外前需补（见 §7 升级路径） |
| 更新 | GitHub Releases + electron-updater | 免费、现成；远端仓库和发布 workflow 已接线。**自动更新只覆盖 NSIS 版**，portable 版靠重新下载 zip |

## 3. 现状与硬约束（均已核对代码）

1. **外壳按源码相对路径拉内核**：`ui/electron/main.js:49-51` `projectRoot = ui/..`；
   `findPython()`（`:79`）找 `projectRoot/.venv/Scripts/python.exe`；
   `spawn(python, [projectRoot/app/server.py], {cwd: projectRoot})`（`:162-167`）。
   打包后 `__dirname` 落进 `app.asar`，这套解析全失效 → **必须按 `app.isPackaged` 分叉**。
2. **内核原有五份各自独立的"程序根"**——**M2a 已收敛到 `core/paths.py`**：
   原 `core/storage.py:31`、`adapters/browser.py:28`、`adapters/file_log.py:33`、
   `core/errors.py:12` 各写一份 `Path(__file__).resolve().parent.parent`，
   外加 `app/server.py:34` 的 `ROOT`（名字不同、看着像纯引导语句，实际管着
   `save_path` / 打开目录 / `/api/media` 三处落点，只搜 `PROJECT_ROOT` 抓不到）。
   冻结后 `__file__` 落在只读 bundle 内，这些根会全部指向 `_internal`。
   `save_dir` 是另一回事、**机制不同**：它保持相对字符串（`download_service.py:864` 拼路径），
   实际按**当前工作目录**解析——外壳现在传 `cwd: projectRoot`，所以源码态恰好看不出来。
   幸而 `ConfigDB(db_path=…)`（`:514`）与 `get_db(db_path=…)`（`:1590`）已有注入缝。
3. **浏览器有两条路，打包态只剩一条**（r2 核心）：
   `PlaywrightBrowser.ensure_ready()`（`adapters/browser.py:118`）按 `cdp_endpoint` 分叉——
   非空走 `_attach_remote()` 用 `connect_over_cdp` 接管外部浏览器，为空才走
   `_launch_own()` 自己拉 Chromium。而 `main.js:146` **无条件**传 `--cdp-port`，
   `server.py:211` 据此必定设 `cdp_endpoint` → **打包态 `_launch_own()` 不可达**。
   接管目标怎么认出来：视图先加载 `apiBase/__browser_view`（`main.js:307`），
   适配器按 `BROWSER_VIEW_MARKER`（`browser.py:32`）从 target 列表里筛。
   两个开关缺一不可（`main.js:600-601`）：`remote-debugging-port` 暴露端点、
   `remote-allow-origins` 过 Chromium 111+ 的 WebSocket 来源校验。
   **`find_chromium()` 与 `browsers/` 只服务 CLI（`app/main.py:311`）和
   `tools/diagnose_*` / `test_downloader`，这些都不进包。**
   2026-09-25 顺势给这条仅 CLI 可达的路径加了回退：`browsers/` 没命中就找系统
   Edge/Chrome（Playwright `channel`，`browser.py` 的 `system_browser_channel()`），
   再没有才交给 Playwright registry。仓库里 `browsers/` 本就不存在，这下 CLI
   也不需要先 `playwright install` 了。**与打包无关，不构成包内兜底**（§7 的
   「接管失败无兜底」风险仍在）。
4. **登录态的持有者是外壳，不是内核**：内嵌视图用独立分区 `partition: "persist:douyin"`
   （`main.js:301`），而 `connect_over_cdp` 接到的 Playwright 只看得见默认上下文
   （实测那边 0 条 cookie，真实分区 50 条含 `sessionid`）。所以登录态靠
   `main.js` 的 cookie 桥双向同步（`/api/cookies/import` ↔ `/export`，
   见 `main.js:316-337`）。**这条桥是新方案下浏览器路径的一部分，必须随 M3 一起验。**
5. **无 git 远端、无 electron-builder 配置、无 `packaging/` 目录**（已确认）。
   版本三处一致 1.0.0（`pyproject.toml` / `ui/package.json`），对齐成本低。
6. **凭据红线**：`config/config.db` 含明文 cookie，**绝不能进包**；首跑在 userData 建空库。

## 4. 交付物组成

两种交付物**共用同一份应用目录**（electron-builder 的 `dir` 产物），只是一个被安装程序包装、
一个直接压成 zip：

```
DouyinVideo/                     ← 共用载荷（`dir` 产物）
├── DouyinVideo.exe                  Electron 外壳（自带 Chromium，就是界面里那个浏览器）
├── PORTABLE                         空标记：只有 zip 那份带它，安装版没有（M2c 数据根判据）
├── resources/
│   ├── app.asar                     electron/ 主/预加载（**只有外壳代码**）
│   ├── ui-dist/                     前端构建产物：**解在 asar 外面**
│   └── kernel/                      PyInstaller onedir 冻结内核
│       ├── douyin-kernel.exe
│       └── _internal/               playwright driver、greenlet、rich、core/adapters 数据…
```

**没有 `resources/browsers/`** —— r2 删掉的一整层，见 §2。

**前端为什么在 asar 外面**：界面由内核的静态服务托管（外壳加载 `${apiBase}/`，
`main.js:276`），而冻结的 Python 进程读不进 `app.asar`——那是 Electron 的虚拟文件系统，
只有 Node 侧解得开。所以 `ui/dist` 用 `extraResources` 解到 `resources/ui-dist`，
外壳按 `--static <resourcesPath>/ui-dist` 传进去（见决策记录 D36）。
另一种写法（外壳 `loadFile` 读 asar 内的前端、内核不管静态）会牵出 `file://` 来源的
跨域与令牌问题，收益不值这个价。

**"asar 里只有外壳代码"要靠依赖归类才成立**：electron-builder 默认把 `dependencies`
整个塞进 asar，而 `vue`/`naive-ui`/`vue-router`/`@vicons` 只是 vite 的**构建期**依赖
（已经打进 `ui-dist` 的 bundle），首版实测因此多出 **16007 个文件 / 61.8MB** 纯死重。
首版用 `- "!node_modules/**"` 排掉过（asar 7 条目 / 39KB，包体积 193.3→182.6MB），
但 M5 外壳要 `require('electron-updater')`，那条排除会把它一起排掉，症状是"双击没反应"。
现在改为：**四个前端包放 `devDependencies`，`dependencies` 只留运行期真需要的**，
让 builder 自己去收敛生产依赖树。实测 asar **260 条目 / 1.16MB**（多出来的就是 updater）。
排除规则是第二份真相，会和真实依赖漂移；归类只有一条真相，加依赖时不可能忘了改这里
（见决策记录 D41）。外壳侧的其余约束不变：只 `require('electron')` + node 内置 + 同目录 js。

发布时产出四个文件到 GitHub Releases：

| 产物 | 由什么生成 | 用途 | 自动更新 |
|---|---|---|---|
| `DouyinVideo-Setup-1.0.0.exe` | NSIS 包装上面的载荷 | 普通用户双击安装到 `%LOCALAPPDATA%\Programs\DouyinVideo\` | ✅ electron-updater |
| `DouyinVideo-Setup-1.0.0.exe.blockmap` | NSIS 一并产出 | 增量更新的块映射；缺失时安装版仍可更新，但会退化为整包下载 | — |
| `DouyinVideo-1.0.0-portable.zip` | 直接把载荷压成 zip | 解压到任意目录，双击里面的 `DouyinVideo.exe` 即用 | ❌ 重新下载 zip |
| `latest.yml` | electron-builder 一并产出 | electron-updater 的清单 | — |

> **M4 首版没有 `latest.yml`**，因为当时 `publish` 还处于注释状态。M5 已把
> `publish` 指向真实的 `xingyu1024/DouyinVideo`；`tests.yml` 在 tag 构建后
> 把上面四个文件统一上传，安装版会据此查 GitHub Releases。

运行时写入位置（**都不在安装/解压目录内，除非可写**）：

```
安装版      %APPDATA%\DouyinVideo\config.db            配置库（含 cookie）
            <数据根>\video\                            下载产物（首装可让用户改到别处）

portable 版 <解压目录>\data\config.db                  若该目录可写 → 配置跟着 U 盘走
            否则回落到 %APPDATA%\DouyinVideo\          若被丢进只读位置也能跑
```

## 5. 分阶段实施（每阶段可独立验收，按顺序推进）

r2 重置过一次状态，此后按 §5 顺序逐项重跑；每个里程碑都以**当次实测证据**为准，
源码态通过不算冻结态通过。凡是要"装出去的包"才能测的，都必须在 M4 产物上复测一遍。

### M1 — 内核冻结跑通　✅ 已验证（2026-09-25，r2 收窄范围）

r2 把 M1 的**范围收窄**：只验"Python 内核能不能脱离 `.venv` 冻结运行"，
**不再包含浏览器**——因为新方案的浏览器路径依赖 Electron 在场，
那部分验证搬到了 M3。这条边界要说清楚，否则会误以为 M1 绿了就万事大吉。

构建命令（**已重跑确认**，PyInstaller 6.17.0 + Python 3.14.2，34 秒）：

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --noconsole `
  --name douyin-kernel --distpath dist\kernel --workpath build\kernel `
  --specpath packaging --paths . `
  --collect-all playwright --collect-all greenlet --collect-all rich `
  --exclude-module PIL app\server.py
```

> `--exclude-module PIL` 是 **2026-10-07** 加的，不是当初那条命令的一部分：那天起
> `.venv` 里多出了 Pillow（`pip show pillow` 的 Required-by 为空，没人依赖它），
> `rich → pygments.formatters.img` 里那句可选导入 `try: from PIL import Image` 就顺着解析得到，
> PyInstaller 再挂上 PIL 自己的钩子，把整套 `*ImagePlugin` 收进包 ——
> 实测 `_internal\PIL` **13.4MB**，冻结内核 131MB → 145MB（详见笔记 N53）。
> 内核这条链运行时一个像素都不处理，排掉之后 `GET /api/health` 照旧 200。

验收（逐项打勾，全部要在冻结 exe 上跑）：

| 验证点 | 状态 | 实测结果（2026-09-25，`dist/kernel/douyin-kernel/`） |
|---|---|---|
| 启动与握手 | ✅ | `READY http://127.0.0.1:10030` 正常读到手腕。**`--noconsole` 不破坏 stdout 管道**（M3 前提，实测成立） |
| 导入链 | ✅ | `GET /api/health` 200 且有正文：playwright / greenlet / rich / http.server 全通 |
| 鉴权 | ✅ | 缺 `X-Auth-Token` → 401 |
| `--db` 注入缝 | ✅ | 空库首跑建出 schema v**4**，`/api/system/info` 回的 `db` 就是注入路径 |
| 静态服务 | ✅ | `--static ui/dist` 下 `GET /` 与 `GET /__browser_view` 均免 token 可取 |
| 产物体积 | ✅ | 解压后 **131MB**；`_internal/playwright` 占 **100MB**（node driver），exe 本体 9.2MB，其余是 python314/sqlite/rich/greenlet |
| 干净退出 | ✅ | `POST /api/system/shutdown` → 退出码 0，stderr 全程为空 |

探针脚本按 `--port 0 --token … --db <临时库> --static ui/dist` 拉起，**CWD 刻意设成空目录**
（证明冻结内核不再靠 CWD 找东西）。14 项断言全绿。

**M1 明确不验**：`connect_over_cdp` 接管 Electron（→ M3-0）、`_launch_own` 自建浏览器
（新方案不用）、以及**完整采集下载链路**——那条路要浏览器，因此必然依赖 Electron 在场，
它属于 M3 的验收而不是 M1。M1 只证明"内核自己活着"。

### M2 — 数据目录与路径注入

改动面比初稿估的大，且分成风险完全不同的三块，故拆子步。

**M2a — 统一五份"程序根"，接 `DY_DATA_ROOT`**　✅ 冻结态已实测（2026-09-25）
（代码提交于 `c177085`；此前只有源码态证据，现在 M1 的冻结 exe 上补跑了落点验证）

- 新增 `core/paths.py` 作为唯一出口：优先 `DY_DATA_ROOT`，其次冻结态
  （`getattr(sys, "frozen", False)`）回落 `%APPDATA%\DouyinVideo`，都没有则沿用
  `__file__/../..`。放 `core/` 是因为 `adapters → core` 是允许方向，反过来会被
  `test_downloader.py` 的 `[8] 架构边界` 用例拦住。
- **实现时把根拆成了两个**：`APP_ROOT`（程序在哪，冻结态是 exe 目录）
  与 `DATA_ROOT`（数据写哪，喂库与日志）。合并成一个会立刻踩到新问题是：
  随包资源属只读载荷、不该跟着可写根跑，旧配置迁移文件同理。
  （r2 之后随包资源只剩 `app.asar`，`APP_ROOT` 喂 `find_chromium` 这条用途降级为仅 CLI。）
- 五处收口：`core/storage.py`、`core/errors.py`、`adapters/browser.py`、
  `adapters/file_log.py`、`app/server.py`（另 `tools/log_cli.py`、
  `download_service.py` 的 `DownloadList.txt` 跟进）。`/api/media` 的越界护栏
  从「项目根以内」改为「数据根以内」。
- 日志首屏的「项目根目录」一行换成「冻结 / 程序目录 / 数据目录」三行。
- 内核**只认这一个环境变量**，不去分辨自己是安装版还是 portable 版。
- **冻结态落点已实测**（M1 同一批产物，CWD 设成空临时目录）：
  - 不设 `DY_DATA_ROOT`：`save_dir` = `%APPDATA%\DouyinVideo\video`、
    `log_dir` = `…\video\Log`、`db` = `…\config\config.db` —— 默认回落成立；
  - 设 `DY_DATA_ROOT=<临时目录>`：三个根**全部**跟着挪走 —— 内核只认这一条缝成立；
  - `_internal/` 里**没有任何 `.db` / `.log`** —— M1 旧记录里"日志写进
    `_internal\video\Log\`"那个故障已不复现；
  - 日志首屏的「冻结 / 程序目录 / 数据目录」三行按预期分开。
  - `tools/test_paths.py` 17 项继续守源码态各形态的解析规则。
  **M4 出真包后仍要在安装版 / portable 版上各复测一次**（§8 第 3、7 条）。

**M2b — `save_dir` 从"跟着 CWD 走"改成"跟着数据根走"**　✅ 已完成（2026-09-25）
- 现状：`save_dir` 全程是相对字符串，`download_service.py:864` 拼完直接交给 OS 解析，
  所以真正的根是 **CWD**（外壳传 `cwd: projectRoot`）。源码态两者重合，问题被掩盖。
- **初稿把风险押错了地方**：这里写的"旧文件扫描/去重要按同一套根比对，根一挪就整批
  失配 → 重复下载"，读代码时被推翻——去重走的是 `ConfigDB.downloaded_aweme_ids`
  （`storage.py:1314`，`WHERE status='success' AND aweme_id IN (…)`），
  **判据里根本没有路径**。所以"改保存根导致重复下载"这个担忧不成立，
  路径只影响第二道 `skip_existing` 的文件存在性检查（`fetcher.py:115`），
  而它在源码态逐字不变。
- 真正的风险在**落库格式**：`download_record.file_path` 存的一直是相对数据根的串
  （真实库 250 条无一反例，`tools/test_save_root.py` 【7】只读核对过）。
  写入侧一旦改成绝对路径直接落库，`UNIQUE (aweme_id, file_path)` 会把同一作品记成两行，
  整个数据根目录也就再也搬不动了。
- 落地做法：**只在文件系统边界上锚定，存储层格式不动**。
  - `core/paths.py` 新增两个方向互逆的锚点：`data_path()`（相对 → 补数据根，
    绝对原样）与 `to_data_relative()`（数据根以内 → 相对串，以外保留绝对）；
  - 写入侧三个出口收口：`download_service._directory()`（所有目录与 `job.dest`
    的唯一来源）、`author_service.rename_author_dirs()`（改名找旧目录）、
    `_write_record()` 落库前转回相对串。`/api/media`、`open_path`、`system_info`
    读取侧本来就按数据根还原，不动。
  - 先例是 `adapters/file_log.py:59` ——M2a 就给日志目录做过同一件事，这次是补齐。
- 验收方式改了：不再"改前改后对真实库跑采集比 `skipped`"（那要动真实数据），
  而是 `tools/test_save_root.py` 30 项——把数据根与 CWD 分到两个临时目录跑采集，
  断言产物只进数据根、CWD 里什么都不长、`file_path` 仍是相对串、
  按数据根能还原出真实文件（读写闭环）、绝对覆写位置不受影响；
  外加一条源码态回归：CWD 恰等于数据根时 `data_path(x)` 与旧的相对解析**逐字相同**。
  变异验证：把锚点退回恒等函数，30 项里 8 项立刻红。
- **M4 出真包后仍要在安装版 / portable 版上各复测一次**（§8 第 3、7 条）。

**M2c — 外壳算出数据根并注入**　✅ 判定已实现并测过（2026-09-25）· 打包态端到端待 M4 真包复测
- **判据改过一次**：初稿写"探测 exe 目录可写 → 用 `<exe 目录>\data`"。这条与 §11 定的
  安装位置自相矛盾——NSIS 装到 `%LOCALAPPDATA%\Programs\DouyinVideo`，那本来就是用户
  自己拥有的可写目录，光看可写性会把**安装版**也判成 portable，于是 §8 第 2 条验收
  （cookie 落 `%APPDATA%`）永远不成立，更要紧的是 NSIS 卸载连程序目录一起删 = 连配置
  和下载产物一起没。现改为**标记文件驱动**：
  - `PORTABLE` 标记存在 **且** exe 目录可写 → `<exe 目录>\data`（portable 语义：整份带走）；
  - 没有标记 → `app.getPath('userData')`（安装版，即 `%APPDATA%\DouyinVideo`）；
  - 有标记但目录不可写（zip 被丢进 `Program Files` 或只读介质）→ 回落用户目录，
    并把这一条以 **warn** 写进统一日志——用户以为数据跟着文件夹走，实际没有，必须留话；
  - 开发态（`app.isPackaged` 为假）两条都不走：注入空 = 不注入，内核自己按仓库根解析，
    与改造前逐字一致。
- 判定落在新模块 `ui/electron/data-root.js`，不在 `main.js` 里：`decide()` 是纯函数
  （探测结果当参数注入），"不可写"这一档不必真造一个只读目录就能测。
  `tools/test_data_root.py` 37 项覆盖四种走法 + 真实探测（不留 `.write-test-*` 残骸、
  目录不存在时不抛）+ `main.js` 接线（`setPath('userData')` 必须排在 `whenReady` 之前）。
- 结果一次定终身：`main.js` 在 ready 之前算一次，同时喂 `app.setPath('userData')`
  （Electron 缓存与 `persist:douyin` 登录分区都从这里派生）与内核的 `DY_DATA_ROOT`，
  并把结论（含 `source` 与回落警告）推成内核日志首屏的一行。
  子进程 `cwd` 顺带改成数据根——打包态 `projectRoot` 在只读 bundle 里，
  而写入侧本已不依赖 CWD（M2b），这里只是提前排掉一个 M3 的雷。
- **可写性探测必须真造临时目录再删**：`fs.existsSync` 与权限位在 NTFS 上都会骗人。
- 下载产物默认 `<数据根>\video`，首装允许用户改到别处（M2b 后按数据根解析）。
- 验收（已测部分）：判定四走法 + 探测 + 接线共 37 项全绿；开发态实起 Electron 无回归
  （`test_ui_e2e.py` 85 项）。
- 验收（留给 M4，出真包后各跑一次）：装到 `Program Files` 这种只读位置能正常写库、
  下载、看日志；**同一份解压目录**拷到桌面（可写）时 `config.db` 落在它旁边的 `data\` 里。

### M3 — 外壳按打包态分叉 + **CDP 接管实测**（新方案的决胜点在这里）
**M3-0 ✅ 已通过（2026-09-25）** · **M3 主体 ✅ 已通过（2026-09-25）**

r2 之后，**"冻结内核能不能接管 Electron 的 Chromium"是整条方案唯一没被任何实验
碰过的假设**，也是旧 M1 那份证据失效后剩下的空洞。它必须排在 M3 最前面，
不通过就要回到 §2 重议是否恢复打包 Chromium。

- **M3-0（前置，一票否决）**：拿 M1 的冻结 exe 手工配一个最小 Electron 外壳
  （或让源码态外壳去拉冻结 exe），验 `connect_over_cdp` 能否接管 Electron 38 的 Chromium、
  认得出 `__browser_view` 标记页、cookie 桥能把登录态同步进内核。
  **顺带记录 Electron 38.8.6 实际带的 Chromium 版本号**，作为 §7 版本耦合的基线。

  ✅ **已通过（2026-09-25）——r2 的生死题落定。** 冻结 exe + 一个只复现 CDP 相关三件事的
  最小外壳（两个开关 + `persist:douyin` 视图加载 `/__browser_view`），6 项断言全绿：

  | 验证点 | 实测 |
  |---|---|
  | Electron 暴露可接管页面 | `/json/list` 里认得出带 `__browser_view` 标记的 target |
  | **冻结 Playwright `connect_over_cdp`** | 通。接管后 `page` 就绪 |
  | 在接管到的页面里干活 | `POST /api/browser/open` → 导航到 `https://example.com/` 成功回读 URL |
  | **Chromium 版本基线** | Electron 38.8.6 带的是 **Chrome/140.0.7339.249** |
  | 退出 | 内核与外壳都退码 0 |

  唯一"失败"的是接管后的 `_bootstrap()` 登录检测（裸外壳没 cookie、也没人扫码），
  **属预期**，反而多证了一件事：`ensure_ready()` 是先 `connect_over_cdp` 再开个人页，
  错误停在登录环节就说明接管那一步真的通了。
  **尚未覆盖**：cookie 桥同步登录态、真实抖音页采集与下载——那两条要真外壳，留在 M3 主体。
  探针在临时目录（`D:\tmp\m30\`），是一次性验证物，不入库。
- **M3 主体 ✅ 已完成（2026-09-25）**——真外壳（不是 M3-0 的最小外壳）拉起冻结内核，
  界面、接管、登录态桥、真实采集与下载一次跑通：

  | 验证点 | 实测 |
  |---|---|
  | 打包分支生效 | 日志 `启动内核（packaged）：…douyin-kernel.exe --port 0 --token … --cdp-port …`，**argv 里没有 `app/server.py`** |
  | 冻结内核握手 | `READY http://127.0.0.1:4777` → 四页照常（`test_ui_e2e.py` **85/85**，与源码态同条件对照） |
  | 数据根注入 | `/api/system/info` 与日志首屏都指向注入的根（**顺带第一次在冻结态验到 M2b**） |
  | CDP 接管 | `/json/list` 认得出 `__browser_view`；内核日志「已接管内嵌浏览器视图」 |
  | **cookie 桥** | 「内嵌浏览器已是登录态（48 条 cookie）」——M3-0 留的洞补上了 |
  | **真实采集 + 下载** | 主页模式采集 35 个作品，去重跳掉已下的，实下产物落进注入的数据根 `video\主页\…\*.mp4`（非空） |

  判定拆到新模块 `ui/electron/kernel-launch.js`（`buildPlan` / `buildArgs` 纯函数），
  `main.js` 只负责取 `app.isPackaged` 与解释器。开发期用 `DY_KERNEL_DIR=<装着
  douyin-kernel.exe 的目录>` 让真外壳走打包分支——**没有这个口子，M3 的验收就只能等 M4
  出完包**，而设计稿写死了"源码态通过不算冻结态通过"。用例 32 项（`test_kernel_launch.py`）。
- 冻结内核若 `cdp_endpoint` 为空（即有人绕过外壳直接跑 kernel），
  要给**明确报错**而不是 `_launch_own()` 那句"未找到内置 Chromium"——
  打包态那条路是死路，报错信息不该把人往装浏览器的方向带。
  ✅ 已落地：`PlaywrightBrowser._reject_headless_launch()`（用例见 `test_browser.py` 【6】，
  该套件 23 → 29 项）。
  （原计划里"顺手清掉 `adapters/browser.py` 头部那句说错的注释"已在提交 `5b72d31` 做完。）
- 源码态（`yarn start`）保持原样，两条路共存，用 `app.isPackaged` 判定。✅
- **一条踩到的坑，M4 必须照做**：`dist/kernel/` 里那份 04:53 打的旧内核**早于 M2b 的提交**，
  用它跑验收时 8 个任务全被 `skip_existing` 报"文件已存在"跳过——因为旧代码仍按 CWD 解析
  `save_dir`，而 CWD 是仓库根、那里真有文件。换成重打的内核就正常落进数据根。
  **结论：M4 的构建脚本必须先 PyInstaller 再 electron-builder，绝不能复用 `dist/` 里的存货。**

### M4 — electron-builder 出安装包 + portable ✅ 本机已过，干净 VM 待测（2026-09-25）
- 加 `electron-builder.yml`：win targets 同时给 `nsis` 与 `dir`；`extraResources` 只挂
  `kernel/`（r2：不再挂 `browsers/`）；`asar: true`；`perMachine: false`。
- portable 产物：`dir` 输出目录用脚本压成 `DouyinVideo-<ver>-portable.zip`，
  **压之前往目录里放一个空的 `PORTABLE` 标记文件**——它是 M2c 数据根判定的唯一信号
  （`ui/electron/data-root.js` 导出的 `MARKER_FILE`），Setup.exe 那条路不放。
  **明确不用 electron-builder 的 `portable` target**（单文件每次启动自解压到 `%TEMP%`，
  与 §2 否决 onefile 的理由冲突）。
- `ui/package.json` 加 `dist` 脚本与 devDep；一键脚本 `packaging/build_release.ps1`：
  `yarn build` → PyInstaller → `yarn dist` → 放标记 + 压 portable zip。
- 验收：干净 Windows VM 上**两条都测**——Setup.exe 双击装好能用；
  解压 zip 到任意文件夹，双击里面的 exe 也能用且配置落在旁边。
  **M2a / M2b / M2c 的冻结态落点在这一格复测**（安装版数据进 `%APPDATA%`、
  portable 进 `<目录>\data`、portable 放进只读位置时按 warn 回落）。

**本机实测（portable 那条路，27 项验收探针全绿）**

| 项 | 结果 | 证据 |
|---|---|---|
| 一键脚本跑通 | ✅ | 五步走完 `BUILD_EXIT=0`，PyInstaller 62s + builder 31s |
| 载荷布局 | ✅ | `resources/{app.asar, kernel/douyin-kernel.exe, ui-dist/index.html}`，前端与内核都在 asar 外（D36） |
| 真包走 packaged 分支 | ✅ | 外壳打印 `启动内核（packaged）： …\resources\kernel\douyin-kernel.exe --port 0 --token … --cdp-port 5914 --static …\resources\ui-dist` |
| 前端确实从 `resources/ui-dist` 喂 | ✅ | `GET /` 200；首页 `./assets/index-*.js` 取回的字节与磁盘上的文件**逐一相等** |
| portable 数据根 | ✅ | 判定行 `portable：整份解压目录自己就是数据根（data/）`；`data\config\config.db` 建在包内，`persist:douyin` 也没外溢 |
| 与用户数据隔离 | ✅ | 跑前跑后 `%APPDATA%\DouyinVideo` 的 (文件数, 总字节, 最新 mtime) **完全相同** |
| 凭据红线 | ✅ | 整个载荷 + zip 的 769 个条目里没有任何 `.db` / `config.db*` |
| 接管面 | ✅ | CDP 端口可达，`/json/version` 报的是 Electron 自带 Chromium |
| 两个产物 | ✅ | `Setup-1.0.0.exe` 130.4MB、`portable.zip` 182.6MB（769 条目，顶层同时有 `DouyinVideo.exe` 与 `PORTABLE`） |

**这一格踩到的四个坑**（都已固化成 `tools/test_packaging.py` 的检查项或写进运行手册）
1. **`.ps1` 必须带 UTF-8 BOM**。Windows PowerShell 5.1 按系统 ANSI 码页（这台是 GBK）
   读脚本，没 BOM 时中文注释被拆成乱码引号，整份文件解析失败——而且报错位置落在
   **别的行**上，完全看不出是编码问题。第一次"跑成功"其实是 `| tail` 把退出码吃了。
2. **`--ignore-optional` 会把前端构建搞坏**。它顺手跳过了 rollup 的平台二进制
   `@rollup/rollup-win32-x64-msvc`，症状是出包第 1 步 `yarn build` 报 `Cannot find module`，
   看着像前端坏了。而且补装时 `yarn install` 会回 "Already up-to-date" 什么都不做，
   得 `--force`（`.yarn-integrity` 记了上一遍的状态）。
3. **electron-builder 版本被 Node 卡住**：26.14+ `require()` ESM-only 的 `@noble/hashes`，
   Node 20.18 直接 `ERR_REQUIRE_ESM`；锁 26.12.0（详见决策记录 D37）。
4. **asar 默认把 `dependencies` 全塞进来**，61.8MB 死重；见 §4 的排除说明。

**还差的**：Setup.exe 那条路只在**这台机器**上被配置层验过（`perMachine: false` 等），
没真装过——装它会往 `%APPDATA%\DouyinVideo` 写，那是用户的真配置，不能拿来试。
干净 VM 的双产物复测仍属 §8 清单，未做。

**2026-09-26 复跑**（进度拆两条通道 + 任务条双条之后，按"每次改完重新出包"的新约定）：
一键脚本 `BUILD_EXIT=0`，两产物 130.6MB / 182.8MB、zip 仍 769 条目且不含任何 `.db`；
`D:\tmp\m4\probe.py` **27/27 全绿**，包内 `resources/ui-dist` 的 JS 里能搜到本次新增的
`taskbar-batch` 锚点（证明装出去的是新前端，不是存货）。

**2026-10-07 复跑**（v1.0.5，D110 头像那条链 + D111 等待验证那条状态之后）：

- **本机第一次撞上 github 直连不通**：第一遍跑到第 5 步 `read ECONNRESET` 停住。缺的是
  `electron-builder\Cache` 里没有的 `winCodeSign` —— electron 本体与 `nsis` 都有缓存，
  **缺哪样才取哪样**，所以同一台机器会时通时不通。本机代理没开（7897 未监听、注册表
  `ProxyEnable=0`），改走 npmmirror 的两个镜像变量就通（口径已写进运行手册 §2）。
- 第二遍带 `-SkipKernel`（内核第一遍已经重打过）：`BUILD_EXIT=0`，两产物 **134.9 / 189.8MB**
  —— 比 1.0.4 重 4.5 / 7.2MB，按目录做差查出来是 Pillow 进了包（笔记 **N53**）。
- 补上 `--exclude-module PIL` 后**全量重打**：PyInstaller 36s，`BUILD_EXIT=0`，
  两产物回到 **Setup 130.5MB / portable.zip 182.7MB**（zip 767 条目，顶层同时有
  `DouyinVideo.exe` 与 `PORTABLE`），`_internal` 里不再有 `PIL/`，内核目录 `du -sm` = **131**
  （与 1.0.4 齐平）。
- **冻结态复验**（不是源码态）：直接起包内 `resources\kernel\douyin-kernel.exe --port 0`
  → `READY http://127.0.0.1:11274`，`GET /api/health` 回 `version: 1.0.5` 且带本次新增的
  `account: {nickname, avatar_url}` —— 说明 D110/D111 那笔代码真在包里，而排掉 PIL 没伤到运行时；
  包内 `resources/ui-dist` 的 bundle 里搜得到 `/api/account/refresh`、`no-referrer`、
  `waiting_captcha` 和 dock 那句「需要完成一次人机验证」。
- 凭据红线照旧：整个载荷与 zip 里没有任何 `.db`；portable 的 `data\`（含用户那份
  `config\config.db`）在第 1b 步挪走、压完 zip 放回，第一遍失败也照样放回了（`finally` 那段）。
- **仍未做**：干净 VM 的双产物复测还是 §8 那份清单，本机不敢拿 `%APPDATA%\DouyinVideo` 试装。

### M5 — 发布与自动更新 ✅ 发布接线已落地，实发与干净 VM 复测待执行（2026-10-05）

远端仓库已经建立。更新链路、版本单源、`publish` 配置和 Release workflow 都已落地：
推与 `pyproject.toml` 版本一致的 `v<版本>` tag 后，workflow 会在 Windows runner 上
重新出包，并把安装包、`blockmap`、portable zip 与 `latest.yml` 传入对应 Release。

落地位置：`ui/electron/updater.js`（分档/比较/规划/接线四段纯函数 + `attachUpdater`）、
`ui/electron/main.js` 的 `startUpdater()`（窗口建好后延迟 8s 查）、
`core/version.py` + `packaging/sync_version.py`（版本单源与派生）、
`packaging/build_release.ps1` 第 1 步先同步版本。

与 §5 原设想不同的三处（理由见决策记录 D38 / D39 / D40）：
- **开关不看 `publish` 看文件**：`resources/app-update.yml` 存在（builder 只有在配了
  `publish` 时才落它）或 `DY_UPDATE_FEED` 有值，二者皆无则整段跳过、不 require
  electron-updater。于是"远端还没建"与"永远不打算建"都不需要改代码。
- **分档吃的是 M2c 的数据根判定结果**（`dataRootInfo.source`），不另起一套探测：
  `installed` 自动下载并重启安装；`portable` / `fallback` 只报信并给出手工动作；
  源码态短路在前，避免话术自相矛盾。
- 每次判定都往内核统一日志落**恰好一行**（`[外壳]` 前缀，中间态不占行）——
  electron-updater 在打包态只往 console 输出，不落盘等于没发生。

**验收证据（21/21，脚本 `D:\tmp\m5\probe.py`，只动 portable 产物、不碰真配置）**：
本地 `ThreadingHTTPServer` 起一个 `latest.yml` 源，四走法各起一次真包：

| 场景 | 观测到的日志行 |
|---|---|
| 无 `DY_UPDATE_FEED`、无 `app-update.yml` | `更新检查：没有更新源，跳过（portable：整份解压目录就是数据根…）` |
| 有源、远端 1.0.1 > 本地 1.0.0 | `发现新版本 1.0.1（当前 1.0.0）…请重新下载 zip 并整份替换解压目录。`，且**没有**下载行为 |
| 有源、远端 == 本地 | `已是最新版本` |
| 源指向已关掉的端口 | `2026-09-25 18:44:23 WARN [shell] [外壳] 更新检查失败（忽略）： net::ERR_CONNECTION_REFUSED`，程序照常跑 |

另有 `tools/test_updater.py` 80 项（含 5 段纯函数 + 注入假 updater 的接线断言）、
`tools/test_packaging.py` 覆盖版本三处一致、`sync_version.py --check`、
运行期依赖只允许 `electron-updater`、`publish` 指向真实远端，以及 Release workflow
的 tag 校验、产物收集和可重跑覆盖资产。

**还差的**：真推 `v1.0.0` tag 让 workflow 跑通并把四个资产挂到 Release；再发一个
1.0.1 让 1.0.0 的**安装版**走一遍 `quitAndInstall`（本机验不了：装它会写用户的
`%APPDATA%\DouyinVideo`）。干净 Windows VM 的双产物复测仍属 §8 清单。


### M6 — （正式对外前）签名
- 升级路径见 §7。内测阶段跳过。

## 6. 关键技术细节（设计示意，非最终代码）

**PyInstaller onedir 要点**（参数由 `packaging/build_release.ps1` 第 2 步在命令行上给全，
`--specpath packaging` 生成的是 byproduct，被 `.gitignore` 的 `*.spec` 挡着、不必入库）
- `exe(..., console=False)`，`COLLECT` 出 `_internal/`；`--noconsole` 是否破坏 stdout 管道
  已在 M1 重验：不破坏，READY 行照常从管道读出（M4 真包再次确认）；
- 收集依赖**只需** `--collect-all playwright`（含 driver 的 node + package）、
  `--collect-all greenlet`、`--collect-all rich`，不写 `datas` / `hiddenimports` 清单。
  r2 之后 `playwright` 仍不可省：`connect_over_cdp` 要用它的 driver；
- 冻结检测用 `getattr(sys, "frozen", False)`，`core/paths.py` 据此分 `APP_ROOT` / `DATA_ROOT`。

**electron-builder 骨架**（`electron-builder.yml`）
```yaml
appId: com.douyinvideo.app
productName: DouyinVideo
directories: { output: release }
files: ["electron/**/*", "package.json", "!**/*.map"]   # 不含 node_modules：由依赖归类收敛（§4）
extraResources:
  - { from: "kernel", to: "kernel" }        # r2：没有 browsers 这一项了
win:
  target:
    - { target: "nsis", arch: ["x64"] }
    - { target: "dir",  arch: ["x64"] }     # portable 的底稿，构建后自己压 zip
  # signAndEditExecutable: false            # 暂不签名
nsis: { oneClick: false, perMachine: false, allowToChangeInstallationDirectory: true }
publish: { provider: "github", owner: "<you>", repo: "DouyinVideo" }
# 不配 portable target：单文件每次启动自解压到 %TEMP%，与 §2 否决 onefile 的理由冲突
```
`dir` 产物随后由 `packaging/build_release.ps1` 压成 `DouyinVideo-<ver>-portable.zip`。

**外壳分叉**（`main.js`，示意）
```js
const packaged = app.isPackaged;
const kernelExe = path.join(process.resourcesPath, "kernel", "douyin-kernel.exe");
const pythonCmd = packaged ? kernelExe : findPython();
const scriptArgs = packaged ? kernelArgs : [path.join(projectRoot, "app", "server.py"), ...];

// 数据根：可写就用 exe 旁边的 data\（portable 语义），否则回落 %APPDATA%
function resolveDataRoot() {
  const sidecar = path.join(path.dirname(app.getPath("exe")), "data");
  if (writable(sidecar)) return sidecar;              // 试建临时子目录再删来判定
  return app.getPath("userData");                     // %APPDATA%\DouyinVideo
}
const dataRoot = packaged ? resolveDataRoot() : projectRoot;
if (packaged) app.setPath("userData", dataRoot);      // Electron 缓存也落同一处

// r2：不注入 PLAYWRIGHT_BROWSERS_PATH —— 浏览器就是 Electron 自己，没有外部目录要指
const env = { ...process.env, PYTHONUTF8: "1",
  ...(packaged && { DY_DATA_ROOT: dataRoot }) };

// --cdp-port 两条路都照旧无条件传（main.js:146），打包态内核靠它接管本进程的 Chromium
```

## 7. 风险与升级路径

- **【r2 新增·最高】Electron 的 Chromium 成为唯一浏览器依赖，且无兜底。**
  两条具体含义：
  1. **版本耦合**：以后升 Electron = 升抓取用的浏览器内核，抖音侧的兼容性要跟着回归。
     Playwright 1.57 的 `connect_over_cdp` 对 Electron 那套打过补丁的 Chromium 是否
     一直买账，没有官方保证。**M3-0 已记下当前基线：Electron 38.8.6 →
     Chrome/140.0.7339.249**，升 Electron 后接管一失败就先比对这一行。
  2. **无退路**：接管一旦失败（端口被占、target 找不到、协议不兼容），打包态没有任何
     备用浏览器。缓解：M3 里给明确报错文案；真要兜底只能恢复打包 Chromium，
     那等于推翻本条决策。（M3-0 顺带证实 CLI 那条路已有系统浏览器回退，
     但那**不是**包内兜底——打包态压根不执行 `_launch_own()`。）
- ~~**【r2 新增】M1 旧证据不适用**……零证据状态~~ **已消除（2026-09-25）**：
  内核侧按收窄范围重跑通过（§5 M1），"冻结 Playwright 能接管 Electron 的 Chromium"
  由 M3-0 实测证实（§5 M3-0）。r2 的浏览器决策不再有可行性风险。
- **杀软误报**：未签名 + 打包 Python 易被启发式拦截。缓解：onedir、固定发布位、
  提交 VirusTotal 白名单、正式阶段上签名。
- **SmartScreen**：未签名首下会弹蓝条，需给用户"仍要运行"图文指引（写进下载页）。
- **体积（r2 按当前磁盘实测）**：Electron `dist` **325MB** + 冻结内核 **131MB**
  （M1 重跑实测；其中 `_internal/playwright` **100MB**，是随包的 node driver）
  + `app.asar` ≈2MB → 解压后 **≈460MB**。比 r1 的 ≈850MB 少掉整个 `browsers/`。
  安装包与 zip 的压缩比待 M4 实测，别提前给数。
  若日后还想瘦：唯一有分量的一块是 Playwright driver（100MB），
  换成裸 CDP 客户端可省掉，但那是重写 `adapters/browser.py`，不在本期。
- **签名升级**：内测 → 正式，推荐 **Azure Trusted Signing**（~$9.99/月，个人/OSS 友好），
  在 `electron-builder.yml` 的 `win.certificateStore` / signtool 接上即可，不动架构。
- **portable 版专属**：
  - 可写性判定若出错，会出现"配置一会儿跟着文件夹走、一会儿在 `%APPDATA%`"的分裂体验——
    判定结果要写进日志首屏，且**同一次运行内不得改变**；
  - portable 目录被复制多份 = 多份独立 `config.db`（各自要重新登录），属预期但需写进说明；
  - portable 版不参与自动更新，只提示版本，避免它去改写自己所在的解压目录。

## 8. 验收标准（Definition of Done）

**两条产物各跑一遍**，都在一台**没装过 Python/Node/Chromium** 的干净 Windows 11 VM 上：

安装版（`DouyinVideo-Setup-1.0.0.exe`）
1. 双击安装 → 桌面出图标；
2. 启动进主页、扫码登录成功、cookie 落 `%APPDATA%\DouyinVideo\config.db`；
3. 粘贴一个主页链接跑完整下载，产物落用户可写目录、日志正常
   （**这一步同时证明 r2 的浏览器决策成立**：全程用的是 Electron 自带 Chromium）；
4. 内嵌浏览器展开/折叠、四页、设置保存全部工作；
5. 诊断页「冻结 = 是」，且程序目录 / 数据目录两个落点符合预期（M2a 冻结态复测）；
   下载产物与 `download_record.file_path` 都在数据根以内，exe 目录（只读）里没有
   长出新文件（M2b 冻结态复测）；
6. 发 1.0.1 后，1.0.0 能收到更新提示并完成升级。

portable 版（`DouyinVideo-1.0.0-portable.zip`）
7. 解压到桌面文件夹，双击里面的 `DouyinVideo.exe` 直接可用，**无需安装**；
8. 配置落在该文件夹的 `data\config.db`（可写场景）；
9. 把同一个文件夹放进只读位置时，能回落到 `%APPDATA%` 且正常启动；
10. 检测到新版本时给出"请重新下载 zip"的提示，不尝试自更新。

## 9. 明确不做（本期）

- macOS / Linux 打包；Windows ARM64；
- **打包 Playwright Chromium**（r2 决策，理由见 §2 / §7）；
- **把 Playwright 换成裸 CDP 客户端**（能为省 103MB 而动，但属重写适配器，另立一期）；
- 代码签名与公证（内测跳过，M6 再议）；
- Microsoft Store 上架；
- 安装即自动后台更新（先做"提示 + 一键升级"）；
- **electron-builder 的 `portable` 单文件 target**（理由见 §2）；portable 版不做自动更新。

## 10. 工作量粗估

r2 重置过一次状态，此后边跑边记（下列"已完成"均指 2026-09-25 在冻结产物上重跑通过）：

- **M1** 内核冻结：0.5 天  ✅ **已完成**——实跑 34 秒构建 + 14 项断言全绿，范围已按 r2 收窄。
- **M2a** 冻结态落点补验：0.25 天  ✅ **已完成**——随 M1 同批产物一起验，两个分支都覆盖。
- **M2b** `save_dir` 改跟数据根 + 历史 `file_path` 兼容：0.5–1 天  ✅ **已完成**——
  实际只动了写入侧三个出口 + 新套件 30 项；初稿押的"去重会整批失配"经读代码推翻，
  真正的坑是落库格式（见 §5 M2b）。
- **M2c** 外壳算根与可写性回落：0.5 天  ✅ **判定侧已完成**——`data-root.js` + 接线 +
  37 项。判据从"看可写性"改成"看 `PORTABLE` 标记"（理由见 §5 M2c）；
  portable 那档已在 M4 真包上复测通过（数据落包内 `data\`、`%APPDATA%` 未被触碰），
  安装版那档仍待 Setup.exe 真装复测。
- **M3-0** CDP 接管实测（新方案的决胜点）✅ **已完成**——最小外壳 + 冻结 exe，6 项全绿，
  基线 Chromium 140.0.7339.249。**M3 主体** ✅ **已完成**——真外壳 + 冻结内核，
  85 项端到端全绿 + 17 项采集下载探针全绿（含 cookie 桥与真实落盘）。
- **M4** builder 出包 + portable zip：1 天。✅ **本机已过**——一键脚本跑通，
  真 portable 包 27 项验收全绿（见 §5 M4 的证据表与四个坑）。
  **构建顺序不能反：先 PyInstaller 再 builder**（M3 主体用旧 `dist/` 存货踩过一次，见 §5 M3）。
  未做：Setup.exe 真装 + 干净 VM 双产物复测（属 §8 清单）。
- **M5** 发布 + 更新：0.5 天。✅ **发布接线已落地**——更新链路 + 版本单源在真
  portable 包上离线验过 21 项，`publish` 指向真实远端，Release workflow 负责
  出包与上传；新增 80 + 13 项测试。待做：真发 tag 实发、发 1.0.1 让**安装版**
  走一遍 `quitAndInstall`。
- 合计剩余约 **0.5 天**（M1/M2a/M2b/M2c/M3/M4 已收工，M5 只差实发与 VM 验收）。
  r2 省掉了打包浏览器的准备，而它换来的新风险（M3-0）也已实测排除，
  **剩下的全是工程活，没有可行性悬念**。

---

**下一步**：**可行性问题已经问完了**——M1（内核活着）、M2a（东西写哪）、
M3-0（冻结 Playwright 接管 Electron 浏览器）三格全绿，r2 的浏览器决策成立；
M2b（`save_dir` 改跟数据根）已按"存储格式不动、只在文件系统边界锚定"落地，
M2c（外壳算根）判定侧也已落地——数据根由 `PORTABLE` 标记决定，而不是看可写性；
**M3 主体**同日验通过：真外壳拉起冻结内核，接管、登录态桥、真实采集与落盘全部成立。
**M4 同日验通过（本机）**：一键出包跑通，真 portable 包 27 项全绿，
D35（标记定数据根）与 D36（前端解在 asar 外）两条决定在**装出来的东西**上成立。
**M5 发布接线已落地（2026-10-05）**：更新检查按产物形态分档、版本三处单源，
真 portable 包 21 项全绿；`publish` 已指向 `xingyu1024/DouyinVideo`，新增的
`tests.yml` 会在 tag 上重新出包并上传安装包、`blockmap`、portable zip 与
`latest.yml`。还差的是**实发动作**：推 `v1.0.0` tag 并核对 Release 四个资产。
另有两格**不阻塞发布但未做**：Setup.exe 真装复测、干净 Windows VM 的双产物清单（§8）。

## 11. 旧方案（r1）实测留档

以下数字来自 2026-09-25 的一次性 spike（`.spike/`，已删除），**针对的是 r1 方案里
"冻结内核自己拉起 Playwright Chromium"那条现在已决定不用的路径**。
保留是为了不丢信息，**不得当作 r2 的证据**。

- PyInstaller 6.17.0 + Python 3.14.2，三个 `--collect-all` 即够，未写任何
  `datas` / `hiddenimports`，构建 31–46 秒；
- 冻结内核 131MB、`browsers/` 390MB；
- `--noconsole` 不破坏 stdout 管道，READY 行照旧输出；
- `/api/health` 正常、缺 token 返 401、`--db` 注入缝生效、空库首跑建出完整 schema；
- `_launch_own()` 在冻结态能起 node driver 并开出 Chromium 窗口（依赖显式设
  `PLAYWRIGHT_BROWSERS_PATH`；当时 `find_chromium()` 因根塌到 `_internal` 返回 None）；
- 真实下载：备份库 57 条 cookie 判成已登录 → 主页采集 20 条 → 20 个 mp4 落盘 34MB，
  `download_record` 20 条 `success`、`task_run` 一条 `home/completed/20-20-0`，约 20 秒；
- 一次对照实验：老作品链接 `https://www.douyin.com/video/<id>` 报 `SSR 数据切片解析失败`，
  源码态内核 + 同一个库 + 同一个链接报一样的错 → 是作品本身失效，**与打包无关**。

**当前磁盘事实（与本方案无关，只是现状）**：仓库里 `browsers/` 已不存在
（`.gitignore:16` 且目录未创建），`%LOCALAPPDATA%\ms-playwright` 也不存在，
而 UI 照常工作——这本身就是 r2 决策的直接依据。
