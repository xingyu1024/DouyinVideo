# Windows 打包 / 发布方案（设计稿）

> **性质**：前瞻规划，不是现役手册。实现落地后，"怎么打包"并入 `docs/运行与排查.md`，
> 本稿归档或退 `history/`。在此之前它是"准备这么做"的单一事实源。
> 日期：2026-09-25　状态：已确认（含 portable 修订）；**M1 可行性已实测通过**，M2–M5 待开工

## 1. 目标与范围

把这个"Electron 外壳 + 独立 Python 内核 + Playwright Chromium"的桌面工具，
做成**普通 Windows 用户双击即装即用**的产物，并建立可迭代的发布 / 自动更新通道。

- 交付对象：**公开分发**（目标机不预装 Python / Node / 任何依赖）
- 平台：**仅 Windows**（x64；ARM64 暂不）
- 交付形态：**两种并行**——NSIS 安装程序（走自动更新）+ 免安装 portable 目录 zip（拷走即用）
- 内核交付：**PyInstaller 冻结成 exe**
- 浏览器：**内置 Playwright Chromium**（离线可用）
- 签名：**暂不签**（内测阶段，先吃 SmartScreen 蓝条）
- 更新 / 托管：**GitHub Releases** + electron-updater

## 2. 决策汇总

| 维度 | 选择 | 理由 / 代价 |
|---|---|---|
| 内核冻结 | PyInstaller **onedir**（非 onefile） | onefile 每次启动解压到 temp（慢数秒）+ 更易被杀软误报；onedir 启动快、误报低、隐藏导入可控。代价：产物是一个目录而非单文件 |
| Portable 形态 | **`dir` 产物压成 zip**，不用 electron-builder 的 `portable` 单文件 target | 单文件 portable 每次启动把整个应用（实测 ~390MB Chromium + 131MB 内核）自解压到 `%TEMP%`，**与上面否决 onefile 的理由完全冲突**。代价：portable 是"一个文件夹"而非"一个 exe" |
| Portable 数据位置 | 优先 exe 旁边的 `data\`，**目录不可写则回落 `%APPDATA%`** | 保留便携版"配置跟着走"的预期，同时不至于被丢进 `Program Files` 就跑不起来。判定在外壳做，内核仍只认 `DY_DATA_ROOT` 一条缝 |
| Chromium | 打进包，`PLAYWRIGHT_BROWSERS_PATH` 指向 resources | 离线、可预测。代价：实测 `browsers/` **390MB** 全进载荷 |
| 数据目录 | 迁到 `%APPDATA%\DouyinVideo\`（安装版） | 只读安装目录写不进 cookie 库，硬约束 |
| 签名 | 暂不做 | 零成本内测；正式对外前需补（见 §7 升级路径） |
| 更新 | GitHub Releases + electron-updater | 免费、现成；需先建远端仓库（当前无）。**自动更新只覆盖 NSIS 版**，portable 版靠重新下载 zip |

## 3. 现状与硬约束（均已核对代码）

1. **外壳按源码相对路径拉内核**：`ui/electron/main.js:49-51` `projectRoot = ui/..`；
   `findPython()`（`:79`）找 `projectRoot/.venv/Scripts/python.exe`；
   `spawn(python, [projectRoot/app/server.py], {cwd: projectRoot})`（`:140-164`）。
   打包后 `__dirname` 落进 `app.asar`，这套解析全失效 → **必须按 `app.isPackaged` 分叉**。
2. **内核有五份各自独立的"程序根"**（M1 之后重新数过，比初稿多三处；M2a 实现时又漏出第五处）：
   `core/storage.py:31`、`adapters/browser.py:28`、`adapters/file_log.py:33`、`core/errors.py:12`
   都写作 `Path(__file__).resolve().parent.parent` 的具名常量；`app/server.py:34` 的 `ROOT`
   名字不同、看着像纯引导语句，实际管着 `save_path` / 打开目录 / `/api/media` 三处落点——
   M2a 只搜 `PROJECT_ROOT` 时一度漏掉它。冻结后 `__file__` 落在只读 bundle 内
   （M1 实测：日志被写进 `_internal\video\Log\`，`find_chromium()` 报「未找到」），
   注释里"打包后也不会失效"是**错的**。
   `save_dir` 不在这五份里，它**机制不同**：保持相对字符串（`download_service.py:864` 拼路径），
   实际按**当前工作目录**解析——外壳现在传 `cwd: projectRoot`，所以源码态恰好看不出来。
   幸而 `ConfigDB(db_path=…)`（`:514`）与 `get_db(db_path=…)`（`:1590`）已有注入缝。
3. **运行时需一个 Chromium**：`adapters/browser.py:67-69` `find_chromium()` 在
   `browsers/chromium-*/chrome-win64/chrome.exe` 里取版本最高者，喂给
   `playwright.chromium.launch(executable_path=…)`（`:137-145`）。打包要把它一起带上并改指路径。
4. **无 git 远端、无 electron-builder 配置**（已确认）。版本三处一致 1.0.0
   （`pyproject.toml` / `ui/package.json`），对齐成本低。
5. **凭据红线**：`config/config.db` 含明文 cookie，**绝不能进包**；首跑在 userData 建空库。

## 4. 交付物组成

两种交付物**共用同一份应用目录**（electron-builder 的 `dir` 产物），只是一个被安装程序包装、
一个直接压成 zip：

```
DouyinVideo/                     ← 共用载荷（`dir` 产物）
├── DouyinVideo.exe                  Electron 外壳
├── resources/
│   ├── app.asar                     前端 ui/dist + electron/ 主/预加载
│   ├── kernel/                      PyInstaller onedir 冻结内核
│   │   ├── douyin-kernel.exe
│   │   └── _internal/               playwright driver、greenlet、rich、core/adapters 数据…
│   └── browsers/                    Playwright Chromium（chrome-win64/…）
```

发布时产出三个文件到 GitHub Releases：

| 产物 | 由什么生成 | 用途 | 自动更新 |
|---|---|---|---|
| `DouyinVideo-Setup-1.0.0.exe` | NSIS 包装上面的载荷 | 普通用户双击安装到 `%LOCALAPPDATA%\Programs\DouyinVideo\` | ✅ electron-updater |
| `DouyinVideo-1.0.0-portable.zip` | 直接把载荷压成 zip | 解压到任意目录，双击里面的 `DouyinVideo.exe` 即用 | ❌ 重新下载 zip |
| `latest.yml` | electron-builder 一并产出 | electron-updater 的清单 | — |

运行时写入位置（**都不在安装/解压目录内，除非可写**）：

```
安装版      %APPDATA%\DouyinVideo\config.db            配置库（含 cookie）
            %USERPROFILE%\Videos\DouyinVideo\          下载产物（首装可让用户选）

portable 版 <解压目录>\data\config.db                  若该目录可写 → 配置跟着 U 盘走
            否则回落到 %APPDATA%\DouyinVideo\          若被丢进只读位置也能跑
```

## 5. 分阶段实施（每阶段可独立验收，按顺序推进）

### M1 — 内核冻结跑通（最高风险，先做）  ✅ 已验证通过（2026-09-25）

整条链唯一可能推翻方案的假设——「Playwright 在冻结态起不来」——已证伪。冻结内核
**脱离 `.venv`** 完成了一次真实主页采集与下载。

构建命令（PyInstaller 6.17.0 + Python 3.14.2，实测可用）：

```powershell
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --noconsole `
  --name douyin-kernel --distpath dist\kernel --workpath build\kernel `
  --specpath packaging --paths . `
  --collect-all playwright --collect-all greenlet --collect-all rich app\server.py
```

三个 `--collect-all` 就是全部需要的收集，没写 hidden imports 清单，构建 31–46 秒。

| 验证点 | 结果 |
|---|---|
| 启动与握手 | `READY http://127.0.0.1:<port>` 正常输出。**`--noconsole` 也照样写进父进程管道**，外壳判定不受影响（M3 前提，两种构建各验一遍） |
| 导入链 | `/api/health` 应答正常：playwright / greenlet / rich / http.server 全通 |
| 鉴权 | 缺 `X-Auth-Token` 返回 401，与源码态一致 |
| `--db` 注入缝 | 生效；空库首跑能建出完整 schema |
| Playwright + Chromium | node driver 起来、Chromium 真的开出窗口、页面导航成功 |
| 凭据 | 备份库 57 条 cookie → `logged_in=True`，登录后自动刷新到 63 条 |
| **真实下载** | 主页采集 20 条作品 → **20 个 mp4 全落盘、34 MB**，目录与文件名模板正常；`download_record` 写入 20 条 `success`、`task_run` 一条 `home/completed/20-20-0`，字节数与磁盘一致。提交到结束约 20 秒 |

两点排查记录，避免以后重走：

- **路径锚点在冻结态确实塌了**（M2 的硬前提，不是"以防万一"）：`adapters/browser.py` 的
  `PROJECT_ROOT = Path(__file__).parent.parent` 变成 `<dist>\_internal`，于是
  `find_chromium()` 报「未找到」，且 **`save_dir` / `log_dir` 全都写进 `_internal\video\`**。
  验证时能开出浏览器，是因为显式设了 `PLAYWRIGHT_BROWSERS_PATH` 让 Playwright 自己的 registry 找到。
- 老作品链接 `https://www.douyin.com/video/<id>` 会报 `SSR 数据切片解析失败`。
  拿源码态内核 + 同一个库 + 同一个链接做对照，报一样的错——那是作品本身失效，**与打包无关**。

M1 未覆盖、顺延到后续里程碑：`connect_over_cdp` 接管 Electron 内嵌浏览器（M3）、
只读安装位置的可写性回落（M2）。

### M2 — 数据目录与路径注入

M1 之后重新盘过改动面：**比初稿估的大，且分成风险完全不同的两块**，故拆子步。
初稿说"改动集中"是不准确的。

**M2a — 统一五份"程序根"，接 `DY_DATA_ROOT`**  ✅ 已完成（2026-09-25）
- 新增 `core/paths.py` 作为唯一出口：优先 `DY_DATA_ROOT`，其次冻结态
  （`getattr(sys, "frozen", False)`）回落 `%APPDATA%\DouyinVideo`，都没有则沿用
  `__file__/../..`。放 `core/` 是因为 `adapters → core` 是允许方向，反过来会被
  `test_protocol_guard.py` 拦住。
- **实现时把根拆成了两个**：`APP_ROOT`（程序在哪，冻结态是 exe 目录，喂 `find_chromium`）
  与 `DATA_ROOT`（数据写哪，喂库与日志）。合并成一个会立刻踩到新问题是：
  随包的 `browsers/` 属只读载荷、不该跟着可写根跑，而旧配置迁移文件同理。
- 五处各自算根的地方改为 import：`core/storage.py:31`、`core/errors.py:12`、
  `adapters/browser.py:28`、`adapters/file_log.py:33`、`app/server.py:34`
  （另 `tools/log_cli.py`、`core/services/download_service.py` 的 `DownloadList.txt` 跟进）。
  `app/server.py` 那处留存了三处落点：`save_path`、打开目录、`/api/media`——
  后者原本用 `ROOT` 做越界护栏，现在改为「只允许读数据根以内的文件」。
  顺带修掉 `adapters/file_log.py:46` 那处"默认目录 import storage、相对目录又用自己根"的分裂。
  日志首屏的「项目根目录」一行换成「冻结 / 程序目录 / 数据目录」三行——M1 排查时就是靠它定位的。
- 内核**只认这一个环境变量**，不去分辨自己是安装版还是 portable 版。
- 验收：`tools/test_paths.py` 17 项守住各形态解析；源码态 14 套件全绿 + UI 四步与改前一致。
  真实冻结包的落点验证顺延到 M3/M4（需要 electron-builder 产物）。

**M2b — `save_dir` 从"跟着 CWD 走"改成"跟着数据根走"**（风险集中在这，单独一步）
- 现状：`save_dir` 全程是相对字符串，`download_service.py:864` 拼完直接交给 OS 解析，
  所以真正的根是 **CWD**（外壳传 `cwd: projectRoot`）。源码态两者重合，问题被掩盖。
- 难点不在写入而在**读取侧**：`author_service` 的旧文件扫描/去重要拿同一套根去比对
  （`author.save_dir` 还能按作者覆写，见 `download_service.py:863`），
  根一挪，250 条历史记录指向的文件位置判定就可能整批失配 → 重复下载。
- 因此这一步必须自带"历史 `file_path` 兼容"验证，不能跟 M2a 一起提。
- 验收：改动前后对同一份真实库跑采集，`skipped` 计数不变。

**M2c — 外壳算出数据根并注入**
- `app.isPackaged` 时：**根的选择就是安装版 / portable 版唯一的差异**——
  - 探测 exe 所在目录是否**可写**（试建一个临时子目录再删）；
  - 可写 → 用 `<exe 目录>\data`（portable 语义：配置跟着文件夹走）；
  - 不可写 → 回落 `app.getPath('userData')`（即 `%APPDATA%\DouyinVideo`）；
  - 同步 `app.setPath('userData', 同一个根)`，让 Electron 自己的缓存/日志也落一处。
  判定结果写进日志首屏，且**同一次运行内不得改变**。
- 下载产物默认 `<数据根>\video`，首装允许用户改到别处。
- 验收：装到 `Program Files` 这种只读位置能正常写库、下载、看日志；
  **同一份解压目录**拷到桌面（可写）时，`config.db` 落在它旁边的 `data\` 里。

### M3 — 外壳按打包态分叉
- `main.js`：`findPython()` / `spawn` 增一条打包分支——不找 `.venv`，
  直接 spawn `process.resourcesPath/kernel/douyin-kernel.exe`，`cwd` 与路径改走数据根；
  `PLAYWRIGHT_BROWSERS_PATH` 指 `resourcesPath/browsers`。
- 源码态（`yarn start`）保持原样，两条路共存，用 `app.isPackaged` 判定。
- 验收：打包版外壳能拉起冻结内核、四页正常、内嵌浏览器与采集都工作。

### M4 — electron-builder 出安装包 + portable
- 加 `electron-builder.yml`：win targets 同时给 `nsis` 与 `dir`；`extraResources` 挂
  `kernel/` 与 `browsers/`；`asar: true`；`perMachine: false`。
- portable 产物：`dir` 输出目录用脚本压成 `DouyinVideo-<ver>-portable.zip`。
  **明确不用 electron-builder 的 `portable` target**（单文件每次启动自解压到 `%TEMP%`，
  与 §2 否决 onefile 的理由冲突）。
- `ui/package.json` 加 `dist` 脚本与 devDep；一键脚本 `packaging/build_release.ps1`：
  `yarn build` → PyInstaller → 备 browsers → `electron-builder --win` → 压 portable zip。
- 验收：干净 Windows VM 上**两条都测**——Setup.exe 双击装好能用；
  解压 zip 到任意文件夹，双击里面的 exe 也能用且配置落在旁边。

### M5 — 发布与自动更新
- 建 GitHub 仓库（当前无远端）；`electron-updater` 指向 Releases；
  `publish` 配置 + `gh release upload` 或 CI。
- 每个 Release 传三样：`Setup.exe`、`*-portable.zip`、`latest.yml`。
- **自动更新只覆盖安装版**；portable 版在应用内提示"有新版本，请重新下载 zip"，不自我替换。
- 版本策略：单一版本源（建议 `pyproject.toml`），构建时同步进 `package.json` / 安装包 / zip 文件名。
- 验收：发一个 1.0.1，1.0.0 安装版能收到更新提示并升级；portable 版能正确提示新版本。

### M6 — （正式对外前）签名
- 升级路径见 §7。内测阶段跳过。

## 6. 关键技术细节（设计示意，非最终代码）

**PyInstaller onedir 要点**（`packaging/douyin_kernel.spec`）
- `exe(..., console=False)`，`COLLECT` 出 `_internal/`；M1 实测 **`--noconsole` 不破坏 stdout 管道**，
  外壳的 READY 握手照旧能读到；
- 收集依赖**只需** `--collect-all playwright`（含 `playwright/driver` 的 node + package）、
  `--collect-all greenlet`、`--collect-all rich`——**不用手写 `datas` / `hiddenimports` 清单**
  （M1 实测：一条都没写，导入链全通）。spec 文件仍值得存在，是为了固定这三个参数与入口；
- 冻结检测用 `getattr(sys, "frozen", False)`，据此切换 `PROJECT_ROOT` 语义——
  M1 实测确认不切就会把 `save_dir` / `log_dir` / `find_chromium()` 全指向 `_internal`。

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
  target:
    - { target: "nsis", arch: ["x64"] }
    - { target: "dir",  arch: ["x64"] }   # portable 的底稿，构建后自己压 zip
  # signAndEditExecutable: false          # 暂不签名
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

const env = { ...process.env, PYTHONUTF8: "1",
  ...(packaged && {
    DY_DATA_ROOT: dataRoot,
    PLAYWRIGHT_BROWSERS_PATH: path.join(process.resourcesPath, "browsers"),
  }) };
```

## 7. 风险与升级路径

- ~~**Playwright 冻结**（M1）：最大不确定性~~ **已由 M1 实测排除**：`--collect-all playwright`
  足够，node driver 与 Chromium 都能在冻结 exe 里起来，并完成真实下载。
  Nuitka 回退方案保留但**不再预期会用到**。
- **杀软误报**：未签名 + 打包 Python 易被启发式拦截。缓解：onedir、固定发布位、
  提交 VirusTotal 白名单、正式阶段上签名。
- **SmartScreen**：未签名首下会弹蓝条，需给用户"仍要运行"图文指引（写进下载页）。
- **体积（M1 后按实测改写）**：解压后 **≈700MB+**——`browsers/` 实测 **390MB**、
  冻结内核 **131MB**（其中 `_internal/playwright` 占 100MB，是随包的 node driver）、
  Electron 载荷 ≈250MB。安装包估计 250–300MB，portable zip 只会更大且**不参与自动更新**。
  若日后嫌大，§3 决策可回退到"复用系统 Edge"（改 `find_chromium` 走 `channel="msedge"`），
  一次省掉整个 `browsers/`（390MB）——比在内核侧瘦身划算得多。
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
3. 粘贴一个主页链接跑完整下载，产物落用户可写目录、日志正常；
4. 内嵌浏览器展开/折叠、四页、设置保存全部工作；
5. 发 1.0.1 后，1.0.0 能收到更新提示并完成升级。

portable 版（`DouyinVideo-1.0.0-portable.zip`）
6. 解压到桌面文件夹，双击里面的 `DouyinVideo.exe` 直接可用，**无需安装**；
7. 配置落在该文件夹的 `data\config.db`（可写场景）；
8. 把同一个文件夹放进只读位置时，能回落到 `%APPDATA%` 且正常启动；
9. 检测到新版本时给出"请重新下载 zip"的提示，不尝试自更新。

## 9. 明确不做（本期）

- macOS / Linux 打包；Windows ARM64；
- 代码签名与公证（内测跳过，M6 再议）；
- Microsoft Store 上架；
- 安装即自动后台更新（先做"提示 + 一键升级"）；
- **electron-builder 的 `portable` 单文件 target**（理由见 §2）；portable 版不做自动更新。

## 10. 工作量粗估

- ~~M1 内核冻结：**最重**，Playwright 坑点，1–3 天迭代~~  **已完成（2026-09-25）**：
  半天出结论，且一次通过、没动用 Nuitka 回退方案。剩余估时里的最大不确定性已消除。
- M2 拆成三子步后重估（M1 之后发现范围比初稿大）：
  **M2a** 统一四份 `PROJECT_ROOT` + `DY_DATA_ROOT`：0.5 天，低风险；
  **M2b** `save_dir` 改跟数据根 + 历史记录兼容：0.5–1 天，**M2 的风险都在这一格**；
  **M2c** 外壳算根与可写性回落：0.5 天；
  M3 外壳分叉：0.5 天（`--noconsole` 握手已验，省掉一次往返）；
- M4 builder 出包 + portable zip：1 天；M5 发布 + 更新：0.5 天（含建远端）；
- 合计剩余约 **3.5–4 天**（原 3.5–6.5 天；M1 提前收工，但 M2 变宽）。
  portable 只在 M2c/M4 各加一小块，不动主干。

---

**下一步**：**M1 已通过，方案的地基成立**（证据见 §5 M1）。接下来从 **M2（`DY_DATA_ROOT`
与路径注入）** 起——M1 实测已经证明这一步不做，装出去的包会把 cookie 库和下载产物写进程序目录。
