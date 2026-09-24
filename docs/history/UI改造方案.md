> ⚠️ **本文件已归档**（2026-09-25 文档整理）。它是当时的方案与过程记录，
> **事实以现役文档为准**：[架构](../架构.md) · [数据层](../数据层.md) · [界面](../界面.md) ·
> [运行与排查](../运行与排查.md) · [决策记录](../决策记录.md) · [踩坑笔记](../notes/踩坑笔记.md)。
> 保留理由：Flet 时代的设计已整体作废，留着只为读懂旧截图与旧术语

# DouyinVideo 终端程序 UI 改造方案（Flet）

> ⚠️ **本文档已废弃，仅作历史留存。**
>
> 界面框架最终定为 **Electron + Vue**（Flet 无法把内嵌浏览器的调试端口开放给 Playwright，
> POC 实测否决；Qt WebEngine 页面级 CDP 命令无应答，CEF 装不上 Python 3.13）。
> 现役方案见 `docs/history/系统设计方案.md` 第六节（设计令牌）与附录 G / H / I，
> 以及 `docs/history/POC报告-嵌入浏览器与CDP.md`。
>
> 仍然有效的是：**三层架构与双 Context 的思路**（核心层只依赖端口，
> 终端与界面各自实现）——它已经落地为 `core/ports.py` 的 `TaskContext`
> 与 `adapters/terminal_context.py`、`app/api_context.py` 两个实现。

> 目标：把 `demo.py`（1263 行，纯终端）改造成桌面 GUI，**不破坏现有终端运行方式**。
> 框架：Flet 0.28.3（项目已安装，`main.py` / `assets/` 已就位）。

---

## 一、现状盘点（改造的客观依据）

| 项目 | 位置 | 数量 / 说明 |
|---|---|---|
| `print()` 状态输出 | `demo.py` 全文 | **86 处**，需改为结构化日志回调 |
| `input()` 交互 | 908（主页）、953（喜欢）、995（合集）、1212（菜单） | **4 处**，需改为表单/按钮 |
| rich `Progress` | 763、786、831、854（`DownloadVideo` / `DownloadImageOrMusic`） | **4 处**，需改为进度回调 |
| 统计字段 | `ini.video_count`(633) / `ini.success`(733) / `ini.error`(616,737) | 已有，直接上报即可 |
| `stopFlag` | 59 行声明，**全文未被使用** | 现成字段，接上"停止"按钮 |
| 浏览器约束 | `InitBrowser` 292 行 `headless=False`；939 行注释"采集过程中浏览器不能最小化" | 必须桌面端，扫码/人机验证需人工参与 |
| 配置文件 | `config/config.db`（SQLite，已从 ini/json 迁移完成，见 `docs/history/配置存储.md`） | 设置页的数据源 |

关键结论：**业务函数本身是纯同步阻塞的长任务**（`Home`/`Like`/`MultipleDownload` 一次可跑几十分钟），UI 化最大的风险不是界面，而是**长任务阻塞 UI 线程导致界面假死**。

---

## 二、目标架构：三层 + 双 Context

```
┌─ UI 层 ──────────────────────────────────────────────┐
│  ui/app.py（Flet）：任务面板 · 链接输入 · 设置页 · 日志面板 · 进度与统计 │
└──────────────────┬───────────────────────────────────┘
                   │ 下发任务 / 回调日志·进度·状态
┌─ 调度层 ─────────┴───────────────────────────────────┐
│  core/events.py：TaskContext（回调总线）             │
│  ui 侧运行器：后台工作线程 + 100ms 节流刷新          │
└──────────────────┬───────────────────────────────────┘
                   │ 调用 / 回传状态
┌─ 核心层 ─────────┴───────────────────────────────────┐
│  core/config.py    VideoInit（ini + json 读写）      │
│  core/browser.py   InitBrowser / GetCookies / 更新配置│
│  core/download.py  DownloadByURL / Aweme / Video / 图片音乐│
│  core/tasks.py     Home / Like / Collection / Favorite / 批量 │
└──────────────────────────────────────────────────────┘
```

**双 Context 设计**（保证终端版不被破坏）：

- `TerminalContext`：`log()` → `print()`，`progress()` → rich `Progress`，`ask()` → `input()`
- `FletContext`：`log()` → 日志面板，`progress()` → ProgressBar，`ask()` → 表单输入

两者实现同一接口，核心层只依赖接口。这样 `python demo.py` 照常能跑，UI 只是另一个消费者。

---

## 三、文件拆分方案

```
DouyinVideo/
├── core/
│   ├── __init__.py
│   ├── events.py       # TaskContext 基类 + TerminalContext + 数据结构
│   ├── config.py       # VideoInit 类（从 demo.py 47-288 行整体搬移）
│   ├── browser.py      # InitBrowser / GetCookies / UpdateConfig / UpdateDownloadList
│   ├── download.py     # DownloadByURL / DownloadAweme / DownloadVideo / DownloadImageOrMusic
│   ├── tasks.py        # Home / Like / Collection / Favorite / MultipleDownload
│   └── utils.py        # replace / is_video / ErrorLog / format_file_size 等
├── ui/
│   ├── __init__.py
│   ├── app.py          # Flet 主入口（替换现有 main.py 内容）
│   ├── context.py      # FletContext（回调的 UI 实现 + 节流刷新）
│   ├── panels.py       # 任务面板 / 日志面板 / 统计条
│   └── settings.py     # 设置页（DownloadSettings + NameRule + 下载列表）
├── demo.py             # 保留：改为薄封装，调用 core + TerminalContext
├── main.py             # Flet 入口：ft.app(main)
├── config/
│   ├── config.db       # SQLite 配置库（已完成迁移，见 docs/history/配置存储.md）
│   ├── config.json     # 旧配置，仅作兜底，可归档
│   └── config.ini
├── core/
│   └── storage.py      # 已实现：ConfigDB
└── tools/
    ├── config_cli.py   # 已实现：配置命令行管理
    └── test_storage.py # 已实现：存储层测试
```

---

## 四、回调接口定义（核心契约）

`core/events.py`：

```python
from dataclasses import dataclass
from typing import Optional, Callable

@dataclass
class Progress:
    stage: str = ""            # 采集 / 下载 / 图集
    filename: str = ""         # 当前文件名
    completed: int = 0         # 已下载字节
    total: Optional[int] = None  # 总字节，None 表示不确定
    speed: float = 0.0         # 字节/秒
    current: int = 0           # 当前第几个作品
    count: int = 0             # 本轮作品总数

class TaskContext:
    """核心层与外界的唯一通道。终端与 UI 各自实现。"""

    # ---- 日志 ----
    def log(self, msg: str, level: str = "info") -> None: ...   # info/warn/error/success

    # ---- 进度 ----
    def progress(self, **kw) -> None: ...        # 更新 Progress 的任意字段
    def stats(self, total: int, success: int, error: int) -> None: ...

    # ---- 状态机 ----
    def state(self, s: str, **kw) -> None: ...
    # idle → init_browser → waiting_login(扫码) → waiting_captcha(人机验证)
    #      → collecting(滚动采集) → downloading → done / error / stopped

    # ---- 交互 ----
    def ask(self, prompt: str) -> str: ...       # 替代 input()；UI 下走表单预填，通常不会触发
    def is_stopped(self) -> bool: ...            # 读取停止标记
    def request_stop(self) -> None: ...          # UI 点击"停止"时调用
```

核心层改造示例（`Home`）：

```python
# 改造前
def Home(ini, *url):
    ini.url = url[0] if len(url) else re.findall(...input('请输入用户主页链接：'))[0]
    print('***** 请配合开展人机验证 ... *****')
    ...

# 改造后
def Home(ini, ctx: TaskContext, *url):
    ini.url = url[0] if len(url) else ctx.ask('请输入用户主页链接')
    ctx.state('waiting_captcha', hint='如出现验证码，请在浏览器窗口完成人机验证')
    ...
```

`DownloadVideo` 进度替换（去掉 rich）：

```python
def DownloadVideo(ini, ctx, video, title):
    if os.path.exists(f'{ini.path}/{title}.mp4'):
        ctx.log(f'{title}.mp4 已存在，跳过'); ini.downloaded = 1; return 0
    r = requests.get(video, headers=ini.header, stream=True)
    total = int(r.headers.get('content-length', 0) or 0)
    done, t0 = 0, time.time()
    with open(f'{ini.path}/{title}.mp4', 'wb') as f:
        for chunk in r.iter_content(8192):
            if ctx.is_stopped():            # ← 接上已有的 ini.stopFlag
                r.close(); raise StoppedError()
            if not chunk: continue
            f.write(chunk); done += len(chunk)
            ctx.progress(filename=f'{title}.mp4', completed=done,
                         total=total or None, speed=done / max(time.time()-t0, 1e-6))
    r.close(); return total
```

---

## 五、UI 布局草图

```
┌──────────────────────────────────────────────────────────────────┐
│  抖音作品下载工具                        Cookie: ● 已加载  [刷新]  │
├───────────────────────────┬──────────────────────────────────────┤
│  任务                     │  运行日志                    [清屏][导出]│
│  ○ 主页作品  ○ 喜欢  ○ 合集│  ─────────────────────────────────────  │
│  ○ 收藏      ○ 批量下载    │  17:02:11 初始化浏览器                 │
│                           │  17:02:13 检测到 cookie，尝试登录       │
│  链接：                    │  17:02:20 开始下载首页视频               │
│  [https://v.douyin.com/… ]│  17:02:31 正在下载：xxx.mp4  2.3/8.1MB │
│                           │  ⚠ 图集音乐不可用                       │
│  [ 开始下载 ]  [ 停止 ]    │                                        │
│                           │                                        │
│  当前：xxx.mp4            │                                        │
│  ████████████░░░░░░  62%  │                                        │
│  2.3 MB / 8.1 MB · 1.4MB/s│                                        │
├───────────────────────────┴──────────────────────────────────────┤
│  总数 128   成功 125   失败 3        [ 设置 ]  [ 打开下载目录 ]     │
└──────────────────────────────────────────────────────────────────┘
```

设置页（抽屉或 Tab）字段，通过 `core.storage.ConfigDB` 读写 `config/config.db`：

| 分组 | 控件 | 对应表与字段 |
|---|---|---|
| 下载选项 | 开关 ×6 | `download_settings`: `user_avatar_download` / `video_cover_download` / `video_music_download` / `video_desc_download` / `image_music_download` / `image_desc_download` |
| 下载选项 | 开关 ×3 | `download_settings`: `quick_download` / `frontpage_only` / `force_best_quality` |
| 命名规则 | 输入框 ×4 + 数字 ×1 | `name_rule`: `video_name` / `image_name` / `image_album_name` / `datetime_format` / `desc_length` |
| 起始页 | 输入框 | `download_settings.init_url` |
| Cookie | 只读 + 打码显示 | `cookies` 表（**敏感，禁止明文展示值**），提供"清空并重新扫码"按钮 |
| 批量列表 | 可编辑列表（增删改、启停） | `download_list` 表，按 `list_type` 分组，可显示 `last_error` |

---

## 六、分步实施计划

### 阶段 0：零侵入日志桥接（约 0.5 天，风险最低）
- 新增 `core/events.py`，实现 `TeeIO`（重定向 `sys.stdout`，同时写终端和 UI 缓冲）。
- **不动 demo.py 一行代码**，先把终端输出接进 UI 日志框，验证线程与刷新节流是否稳定。
- 验收：UI 能实时看到原有 print 内容，界面不卡。

### 阶段 1：抽核心层（约 1 天）
- 按第三节拆分文件，`demo.py` 变成调用 `core` 的薄封装。
- 全局替换 `print(` → `ctx.log(`，`input(` → `ctx.ask(`，4 处 rich `Progress` → `ctx.progress(`。
- `VideoInit` 增加 `ctx` 引用（或在函数间透传）；`end()` 改为 `ctx.stats()` 上报。
- 验收：`python demo.py` 行为与改造前**完全一致**（6 个菜单项全跑一遍）。

### 阶段 2：Flet 主界面（约 1.5 天）
- `ui/app.py` 搭出草图布局；`ui/context.py` 实现 `FletContext`。
- `page.run_thread()` 跑任务，线程内 `control.update()`；日志采用 **100ms 批量刷新**（避免每条 print 都触发重绘）。
- 接上"停止"：`request_stop()` → `ini.stopFlag = 1`，在 `DownloadByURL` 主循环、`DownloadVideo` chunk 循环、`MultipleDownload` 列表循环三处检查。
- 验收：扫码登录 + 单用户主页下载全流程跑通，界面全程可响应，停止能生效。

### 阶段 3：进度与设置页（约 1 天）
- 内层进度（单文件字节进度 + 网速 + 剩余时间）、外层进度（批量：第 N/M 个）。
- 设置页通过 `ConfigDB` 读写 `config.db`（接口已就绪：`save_download_settings` / `save_name_rule` / `get_download_list` / `add_download_item`），保存后即时生效（重新 `get_config()`）。
- 状态灯：未登录 / 已登录 / 需重新扫码。
- 验收：改一个开关后立即生效；批量下载能看双重进度。

### 阶段 4：打包分发（可选，约 0.5–1 天）
- 方案 A：`flet build windows`（需本地 Flutter SDK，产物较大）。
- 方案 B：PyInstaller，需把 `browsers/` 作为 data 打包，并设置 `PLAYWRIGHT_BROWSERS_PATH`。

---

## 七、风险与注意事项

1. **路径依赖**：`video/`、`config/`、`browsers/` 全用相对路径，依赖当前工作目录。打包后 CWD 会变，需统一改为基于 `Path(__file__).parent` 解析，否则浏览器启动失败。
2. **Playwright 同步 API 与线程**：`sync_playwright()` 必须在**同一个线程内** start/stop，不能跨线程操作 `ini.page`。建议整个任务（含浏览器生命周期）都在一个工作线程内完成，UI 只通过回调通信。
3. **日志风暴**：`DownloadByURL` 每 5 秒一轮滚动采集，日志量不小。UI 侧必须节流（100ms 合并 + 日志框上限，如保留最近 2000 行），否则内存和重绘都会出问题。
4. **扫码/验证超时**：现有 `wait_for_function(..., timeout=60000)`，UI 下要显示倒计时和"重新登录"按钮，不能让界面看起来卡住。
5. **Cookie 安全**：cookie 存于 `config/config.db` 的 `cookies` 表（已含 66 条明文），设置页必须打码展示、不打印 value，且不要写进日志（现有 `GetCookies` 的日志要注意脱敏）；db 与导出文件均已加入 `.gitignore`。
6. **Flet 版本**：0.28 的 API 与网上大量 0.2x 老教程不兼容（`ft.Icons`、`ft.Colors` 命名、控制更新方式均有变化），写 UI 时按本地安装的 0.28.3 实际 API 为准。
7. **保留回退**：`demo.py` 全程可用，任一阶段出问题都能退回终端模式。

---

## 八、建议的验收清单

- [ ] `python demo.py` 6 个菜单项行为与改造前一致
- [ ] UI 启动 → 扫码登录 → 主页下载 → 正常结束，全程界面不假死
- [ ] 下载中途点"停止"，能在 3 秒内停下且不残留半截文件（或明确标记）
- [ ] 批量下载显示"第 N/M 个"外层进度 + 单文件内层进度
- [ ] 设置页改动后无需重启即生效，并正确写回 `config.db`（可用 `python tools/config_cli.py show` 核对）
- [ ] 异常（网络失败 / 数据解析失败）在 UI 中以红色日志呈现，并写出 `video/Log/` 错误日志
