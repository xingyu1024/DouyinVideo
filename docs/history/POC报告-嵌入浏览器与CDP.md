> ⚠️ **本文件已归档**（2026-09-25 文档整理）。它是当时的方案与过程记录，
> **事实以现役文档为准**：[架构](../架构.md) · [数据层](../数据层.md) · [界面](../界面.md) ·
> [运行与排查](../运行与排查.md) · [决策记录](../决策记录.md) · [踩坑笔记](../notes/踩坑笔记.md)。
> 保留理由：Qt WebEngine / cefpython3 / Electron 三条路的实测数据，是「只剩 Electron」这个选型的唯一证据源

# P0 验证报告：内嵌浏览器 + CDP 单实例

日期：2026-09-23　环境：Windows / Python 3.13 / Playwright / Chromium 140

## 结论摘要

| 候选 | 结论 | 致命原因 |
| --- | --- | --- |
| **PyQt6 / PySide6（Qt WebEngine）** | ❌ **不可用** | CDP 只实现了 Target 等极少数 domain；Playwright 接管时被 `Browser.setDownloadBehavior` 拒绝，页面级 `Runtime` / `Network` 命令全部无应答 |
| **cefpython3（CEF）** | ❌ **装不上** | 66.1 版 wheel 明确拒绝 Python 3.13（`Python version not supported`），官方支持止于 3.11 |
| **Electron 38.8.6** | ✅ **全通** | 七项验收全过，含致命的第 4 项（读响应体）与原生 `Network.getResponseBody` |

> PySide6 与 PyQt6 是同一套 Qt WebEngine 实现，CDP 子系统完全一致，**不需要各自再验一遍**。

代码都在 `poc/`，可以一键复现（见文末）。

---

## 1. Qt WebEngine：连得上，但接不了管

### 现象链（每一步都有实测输出）

```
1. /json/version 与 /json/list 正常返回        ✅  HTTP 端点是好的
2. 浏览器级 WS 握手成功，Target.* 有应答       ✅  能 discover target、能 attachToTarget，
                                                    还拿到了 sessionId
3. Playwright connect_over_cdp 连上后立刻断     ❌  Protocol error (Browser.setDownloadBehavior):
                                                    Browser context management is not supported
4. 绕过 Playwright，用 sessionId 直发命令       ❌  Runtime.enable / Runtime.evaluate
                                                    Network.enable —— 一条都不回，20 秒无响应
5. 直连 page target 的 WS 发同样命令           ❌  连得上，同样无应答
```

第 4、5 步是用原生 WebSocket（不经过 Playwright）验证的，所以结论与 Playwright 无关：
**Qt WebEngine 6.11.2 的 DevTools 端点没有实现 Runtime / Network 这些 domain。**

对照项目的硬性需求：

| 采集依赖 | Qt WebEngine 是否支持 |
| --- | --- |
| 读 XHR 响应体（`Network.getResponseBody`） | ❌ 无应答 |
| 解析 SSR 切片（`Runtime.evaluate` / `page.evaluate`） | ❌ 无应答 |
| 驱动滚动加载（`Input.dispatchMouseEvent`） | ❌ 无应答 |

三条全断，**Qt 路线否决**。

### 顺带排除的假象

第一轮跑出来 Playwright 一律 `socket hang up`，且它连的是 `ws://127.0.0.1:1604/...` ——
端口既不是 Qt 的也不是 Electron 的。根因是这台机器的环境变量里有沙箱代理：

```
HTTP_PROXY=http://127.0.0.1:1604
HTTPS_PROXY=http://127.0.0.1:1604
```

Playwright 抓 `/json/version` 时读了代理，拿回来的 `webSocketDebuggerUrl` 被改写成了代理端口。
**这是环境造成的假阴性**，所有 POC 脚本里都加了 `strip_proxy_env()` 处理，见下一节。

> 这条对生产代码同样有效：将来 UI 进程要 `connect_over_cdp` 到自己的浏览器实例时，
> 必须先清掉代理变量或设 `NO_PROXY=*`，否则在本地也会连不上。建议在做 P3 界面时
> 把它作为装配层的固定动作。

---

## 2. CEF：不是不能用，是舍不得降级 Python

```bash
pip install cefpython3          # 装得上（wheel 无 ABI 标记）
python -c "import cefpython3"   # Exception: Python version not supported: 3.13.14
```

cefpython3 66.1 支持到 Python 3.11，本项目当前跑在 3.13（真机已验证通过）。
选它意味着**把整个项目的解释器降到 3.11 并重新跑一遍真机验证**，
而收益只是"避免写 JS"——不划算。除非将来 cefpython3 发布新版本，暂不选。

---

## 3. Electron：七项全过

```
| # | 验证点                                          | 结果                                    |
| 2 | 调试端口可访问（/json/version）                  | Chrome/140.0.7339.249 · ws=9222         |
| 3 | Playwright 能 attach 到该实例                    | 通过  1 个页面                          |
| 5 | page.evaluate() 可用（SSR 解析依赖它）           | 通过  读到 "POC 测试作者"               |
| 4 | 响应体 response.body()                           | 通过  434 字节，aweme_list=5            |
| 4.1| 原生 CDP Network.getResponseBody                | 通过  414 字节，base64=False            |
| 6 | 鼠标滚轮 / 键盘能驱动滚动                         | 通过  0 → 1500 → 3446                  |
| 7 | 断开后能重连且不崩溃                              | 通过  title=POC 页面                    |
```

两个必要的开关（缺一个都连不上）：

```js
app.commandLine.appendSwitch("remote-debugging-port", port);
app.commandLine.appendSwitch("remote-allow-origins", "*");   // Chromium 111+ 的 WS 来源校验
```

另外在这个沙箱里 GPU 进程会反复崩溃并拖死整个 Electron，POC 里加了
`disableHardwareAcceleration()` + `--disable-gpu`。**这是环境问题，用户真机不一定需要。**

---

## 4. 走 Electron 要付的代价

浏览器控制与下载编排继续留在 Python，`adapters/browser.py` 与 `core/services/*` 基本不动；
界面换成 Electron 后，两边从"函数调用"变成"本地 API 调用"：

| 现在 | 走 Electron 之后 |
| --- | --- |
| UI 直接调用 `DownloadService.download_home()` | Electron 通过 HTTP/WS 调 Python 侧的本地服务 |
| `TaskContext` 的 log/progress/stats 回调 | 变成 WebSocket 推送 + 前端订阅 |
| `is_stopped()` 轮询 | 变成 POST /cancel 接口，或直接转发到 Python |
| 无坑的进程模型 | 两个进程要一起启动、一起退出（谁先崩谁孤儿） |

**落地清单（P3 之前必须先做）**：

1. `app/server.py`：FastAPI（或 Flask）暴露任务、设置、清单、日志四类接口，绑 `127.0.0.1` 随机端口。
2. 启动顺序：Python 内核先起 → 把端口写进临时文件或传参 → Electron 启动后再连。
3. 日志与进度用一条 WebSocket 推，前端做节流（现在 `FileObserver` 已经接了事件总线，复用即可）。
4. 打包：`electron-builder` 打 UI + PyInstaller 打内核，注意 `browsers/` 与 `PLAYWRIGHT_BROWSERS_PATH`。
5. **代理要清**：UI 进程与内核进程两边都要 `NO_PROXY=*`，否则本机 CDP 连接会被改写。

代价估下来是 UI 用 JS 重写 + 一层桥，**不含界面本身约 1~2 天**。

---

## 5. 复现方式

```bash
# 准备（各约 1~3 分钟）
cd poc/embedded_browser && python -m venv .venv
.venv/Scripts/python.exe -m pip install PyQt6 PyQt6-WebEngine
cd ../electron && yarn install
ELECTRON_MIRROR=https://npmmirror.com/mirrors/electron/ node node_modules/electron/install.js

# Electron：七项全过
python poc/electron/run_poc_electron.py

# Qt：第 3 项就断
python poc/embedded_browser/run_poc.py --python poc/embedded_browser/.venv/Scripts/python.exe

# 绕过 Playwright，直接看 Qt 的原生协议能力
node poc/embedded_browser/cdp_probe.js <browser-ws-url>

# 对照实验：确认 Playwright 的 WS 地址有没有被代理改写
python poc/embedded_browser/repro.py --python poc/embedded_browser/.venv/Scripts/python.exe
```

`poc/` 里的 `.venv`、`node_modules`、`node_modules/electron/dist` 加起来约 500MB，
验证完可以直接删掉整个 `poc/`，脚本都在，随时能重建。

---

## 6. 备选（没做 POC，但要知道有这两条）

| 方案 | 说明 | 适用前提 |
| --- | --- | --- |
| **UI 壳 + 独立浏览器窗口** | Qt/PySide6 只做窗口与控件，浏览器仍是 Playwright 独立打开的那个 | 接受"不嵌入"就能立刻开工，零 CDP 风险 |
| **Qt 内嵌 + 原生 Qt API** | 放弃 CDP：用注入脚本 hook `fetch`/XHR 拿响应体，`runJavaScript` 驱动滚动 | 想保留全 Python 且必须嵌入；代价是重写 `adapters/browser.py` 的采集部分，且 hook 比拦截响应体脆弱 |
