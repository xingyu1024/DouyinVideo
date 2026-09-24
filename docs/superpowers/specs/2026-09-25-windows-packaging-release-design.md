# Windows 打包 / 发布方案（设计稿）

> **性质**：前瞻规划，不是现役手册。实现落地后，"怎么打包"并入 `docs/运行与排查.md`，
> 本稿归档或退 `history/`。在此之前它是"准备这么做"的单一事实源。
> 日期：2026-09-25　状态：待评审

## 1. 目标与范围

把这个"Electron 外壳 + 独立 Python 内核 + Playwright Chromium"的桌面工具，
做成**普通 Windows 用户双击即装即用**的安装包，并建立可迭代的发布 / 自动更新通道。

- 交付对象：**公开分发**（目标机不预装 Python / Node / 任何依赖）
- 平台：**仅 Windows**（x64；ARM64 暂不）
- 内核交付：**PyInstaller 冻结成 exe**
- 浏览器：**内置 Playwright Chromium**（离线可用）
- 签名：**暂不签**（内测阶段，先吃 SmartScreen 蓝条）
- 更新 / 托管：**GitHub Releases** + electron-updater

## 2. 决策汇总

| 维度 | 选择 | 理由 / 代价 |
|---|---|---|
| 内核冻结 | PyInstaller **onedir**（非 onefile） | onefile 每次启动解压到 temp（慢数秒）+ 更易被杀软误报；onedir 启动快、误报低、隐藏导入可控。代价：产物是一个目录而非单文件 |
| Chromium | 打进包，`PLAYWRIGHT_BROWSERS_PATH` 指向 resources | 离线、可预测。代价：安装包 +~280MB |
| 数据目录 | 迁到 `%APPDATA%\DouyinVideo\` | 只读安装目录写不进 cookie 库，硬约束 |
| 签名 | 暂不做 | 零成本内测；正式对外前需补（见 §7 升级路径） |
| 更新 | GitHub Releases + electron-updater | 免费、现成；需先建远端仓库（当前无） |

## 3. 现状与硬约束（均已核对代码）

1. **外壳按源码相对路径拉内核**：`ui/electron/main.js:49-51` `projectRoot = ui/..`；
   `findPython()`（`:79`）找 `projectRoot/.venv/Scripts/python.exe`；
   `spawn(python, [projectRoot/app/server.py], {cwd: projectRoot})`（`:140-164`）。
   打包后 `__dirname` 落进 `app.asar`，这套解析全失效 → **必须按 `app.isPackaged` 分叉**。
2. **内核自己也算 PROJECT_ROOT**：`core/storage.py:31-33` `PROJECT_ROOT = __file__/../..`，
   `DEFAULT_DB_PATH = PROJECT_ROOT/config/config.db`（`:33`），`save_dir` 默认 `"video"`（`:146`）。
   冻结后 `__file__` 在只读 bundle 内，写库会失败——注释里"打包后也不会失效"是**错的**。
   幸而 `ConfigDB(db_path=…)`（`:514`）与 `get_db(db_path=…)`（`:1590`）已有注入缝。
3. **运行时需一个 Chromium**：`adapters/browser.py:67-69` `find_chromium()` 在
   `browsers/chromium-*/chrome-win64/chrome.exe` 里取版本最高者，喂给
   `playwright.chromium.launch(executable_path=…)`（`:137-145`）。打包要把它一起带上并改指路径。
4. **无 git 远端、无 electron-builder 配置**（已确认）。版本三处一致 1.0.0
   （`pyproject.toml` / `ui/package.json`），对齐成本低。
5. **凭据红线**：`config/config.db` 含明文 cookie，**绝不能进包**；首跑在 userData 建空库。

## 4. 交付物组成

```
DouyinVideo-Setup-1.0.0.exe   （NSIS 安装程序，per-user）
└── 安装到 %LOCALAPPDATA%\Programs\DouyinVideo\
    ├── DouyinVideo.exe            Electron 外壳（electron-builder 产物）
    ├── resources/
    │   ├── app.asar               前端 ui/dist + electron/ 主/预加载
    │   ├── kernel/                PyInstaller onedir 冻结内核
    │   │   ├── douyin-kernel.exe
    │   │   └── _internal/         playwright driver、greenlet、rich、core/adapters 数据…
    │   └── browsers/              Playwright Chromium（chrome-win64/…）
    │
    └── 运行时写入（不在安装目录）：
        %APPDATA%\DouyinVideo\config.db          配置库（含 cookie）
        %USERPROFILE%\Videos\DouyinVideo\        下载产物（首装可让用户选）
```

## 5. 分阶段实施（每阶段可独立验收，按顺序推进）

### M1 — 内核冻结跑通（最高风险，先做）
- 写 `packaging/douyin_kernel.spec`：入口 `app/server.py`，**onedir**、console=False；
  收集 hidden imports / datas：`playwright`（含 `playwright/driver` 整个包）、`greenlet`、
  `rich`、以及 `core` / `adapters` 的包数据。
- 冻结后**先用命令行直接验证**：`douyin-kernel.exe --port … --cdp-port …` 能起 REST+SSE、
  能 `connect_over_cdp`、能跑一次真实下载。
- 验收：脱离 `.venv`、脱离源码树，冻结内核单独完成一次主页下载。
- 风险：Playwright 冻结是公认坑点（driver 路径、子进程、`PLAYWRIGHT_BROWSERS_PATH`）。
  这步不通，后面全免谈——预留最多时间。

### M2 — 数据目录与路径注入
- 内核：新增 `DY_DATA_ROOT` 环境变量；`storage.py` 在冻结/设了该变量时，把
  `CONFIG_DIR` / `save_dir` / `log_dir` 解析到该根下（`%APPDATA%\DouyinVideo`）。
  用现成的 `get_db(db_path=…)` 缝，改动集中。
- 外壳：`app.isPackaged` 时 `app.getPath('userData')` → 传给内核 env；
  首跑建空库、`video` 落到用户可写目录。
- 验收：装到 `Program Files` 这种只读位置也能正常写库、下载、看日志。

### M3 — 外壳按打包态分叉
- `main.js`：`findPython()` / `spawn` 增一条打包分支——不找 `.venv`，
  直接 spawn `process.resourcesPath/kernel/douyin-kernel.exe`，`cwd` 与路径改走 userData；
  `PLAYWRIGHT_BROWSERS_PATH` 指 `resourcesPath/browsers`。
- 源码态（`yarn start`）保持原样，两条路共存，用 `app.isPackaged` 判定。
- 验收：打包版外壳能拉起冻结内核、四页正常、内嵌浏览器与采集都工作。

### M4 — electron-builder 出安装包
- 加 `electron-builder.yml`（win / NSIS / per-machine=false、`extraResources` 挂
  `kernel/` 与 `browsers/`、`asar: true`）；`ui/package.json` 加 `dist` 脚本与 devDep。
- 一键脚本 `packaging/build_release.ps1`：`yarn build` → PyInstaller → 备 browsers →
  `electron-builder --win`。
- 验收：干净 Windows VM 双击装好、能启动到主页、扫码登录、下一次完整下载。

### M5 — 发布与自动更新
- 建 GitHub 仓库（当前无远端）；`electron-updater` generic provider 指向 Releases；
  `publish` 配置 + `gh release upload` 或 CI。
- 版本策略：单一版本源（建议 `pyproject.toml`），构建时同步进 `package.json` / 安装包。
- 验收：发一个 1.0.1，老客户端能收到更新提示并升级。

### M6 — （正式对外前）签名
- 升级路径见 §7。内测阶段跳过。

## 6. 关键技术细节（设计示意，非最终代码）

**PyInstaller onedir 要点**（`packaging/douyin_kernel.spec`）
- `exe(..., console=False)`，`COLLECT` 出 `_internal/`；
- `datas` 收 `playwright/driver`（node + package）、`core`/`adapters` 里被反射导入的模块；
- `hiddenimports`: `greenlet`、playwright 的 `_impl` 懒加载模块、rich 的 lexer；
- 冻结检测用 `getattr(sys, "frozen", False)`，据此切换 `PROJECT_ROOT` 语义。

**electron-builder 骨架**（`electron-builder.yml`）
```yaml
appId: com.douyinvideo.app
productName: DouyinVideo
directories: { output: release }
files: ["dist/**", "electron/**", "package.json"]
extraResources:
  - { from: "kernel",     to: "kernel" }
  - { from: "browsers",   to: "browsers" }
win:
  target: [{ target: "nsis", arch: ["x64"] }]
  # signAndEditExecutable: false   # 暂不签名
nsis: { oneClick: false, perMachine: false, allowToChangeInstallationDirectory: true }
publish: { provider: "github", owner: "<you>", repo: "DouyinVideo" }
```

**外壳分叉**（`main.js`，示意）
```js
const packaged = app.isPackaged;
const kernelExe = path.join(process.resourcesPath, "kernel", "douyin-kernel.exe");
const pythonCmd = packaged ? kernelExe : findPython();
const scriptArgs = packaged ? kernelArgs : [path.join(projectRoot, "app", "server.py"), ...];
const env = { ...process.env, PYTHONUTF8: "1",
  ...(packaged && {
    DY_DATA_ROOT: app.getPath("userData"),
    PLAYWRIGHT_BROWSERS_PATH: path.join(process.resourcesPath, "browsers"),
  }) };
```

## 7. 风险与升级路径

- **Playwright 冻结**（M1）：最大不确定性。回退：M1 若 PyInstaller 卡死，改 **Nuitka**（编译成 C，
  启动更快、误报更低，构建更慢）——决策表里"冻结成 exe"不变，只换冻结器。
- **杀软误报**：未签名 + 打包 Python 易被启发式拦截。缓解：onedir、固定发布位、
  提交 VirusTotal 白名单、正式阶段上签名。
- **SmartScreen**：未签名首下会弹蓝条，需给用户"仍要运行"图文指引（写进下载页）。
- **体积**：Chromium 主导 ~280MB。若日后嫌大，§3 决策可回退到"复用系统 Edge"（改 `find_chromium`
  走 `channel="msedge"`），省掉 browsers/。
- **签名升级**：内测 → 正式，推荐 **Azure Trusted Signing**（~$9.99/月，个人/OSS 友好），
  在 `electron-builder.yml` 的 `win.certificateStore` / signtool 接上即可，不动架构。

## 8. 验收标准（Definition of Done）

1. 一台**没装过 Python/Node/Chromium** 的干净 Windows 11 VM；
2. 下载 `DouyinVideo-Setup-1.0.0.exe` → 双击安装 → 桌面出图标；
3. 启动进主页、扫码登录成功、cookie 落 `%APPDATA%\DouyinVideo\config.db`；
4. 粘贴一个主页链接跑完整下载，产物落用户可写目录、日志正常；
5. 内嵌浏览器展开/折叠、四页、设置保存全部工作；
6. 发 1.0.1 后，1.0.0 客户端能收到更新并完成升级。

## 9. 明确不做（本期）

- macOS / Linux 打包；Windows ARM64；
- 代码签名与公证（内测跳过，M6 再议）；
- Microsoft Store 上架；
- 安装即自动后台更新（先做"提示 + 一键升级"）。

## 10. 工作量粗估

- M1 内核冻结：**最重**，Playwright 坑点，1–3 天迭代；
- M2 数据目录：0.5 天；M3 外壳分叉：0.5 天；
- M4 builder 出包：0.5–1 天；M5 发布 + 更新：0.5 天（含建远端）；
- 合计约 **3–6 天**，风险集中在 M1。建议先单做 M1 验证可行性，再决定是否全线推进。

---

**下一步**：本稿评审通过后，若要开工，从 **M1（PyInstaller 冻结内核 + 命令行验证）** 起，
它是整条链的地基，且是唯一可能推翻整体方案的一步。
