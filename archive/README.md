# 归档区

这里放的是**已不再参与运行**的历史文件，仅供追溯对照。全部保留、未删除。

程序运行时不会读取本目录；如确已无用，可整体删除而不影响功能。

## 目录说明

| 子目录 | 内容 | 为什么归档 |
|---|---|---|
| `prototypes/` | `TikTokVideo.py`（Selenium 版）、`playwrightVideo.py` | 早期原型。`TikTokVideo.py` 是 Selenium 时代的原始版本；`playwrightVideo.py` 是迁移到 Playwright 的第一版。均无代码引用。 |
| `scripts/` | `parse_config.py`、`update_config_keys.py`、`update_config_structure.py` | 配置从 ini/json 迁到 SQLite 过程中的一次性脚本，迁移已完成。 |
| `tests-old/` | `test_cookie*.py`、`test_final_verification.py`、`test_multiple_download_logic.py`、`test_new_structure.py` | 早期零散验证脚本，功能已由 `tools/test_*.py` 覆盖。 |
| `config-old/` | `config.ini`、`config.json`、`DownloadList.txt` | 迁移源与兜底文件。**内含明文 cookie，已加入 `.gitignore`，切勿提交或外传。** |
| `browser-selenium/` | `Chrome/`（约 20MB） | Selenium 时代的 `chrome.exe` + `chromedriver.exe`。现使用 `browsers/chromium-1200`（Playwright 管理）。 |
| `flet-assets/` | `icon.png`、`splash_android.png` | Flet 时代的界面资源。项目已无 flet 依赖（见 `pyproject.toml`），全仓库零代码引用。 |
| `poc/` | `embedded_browser/`（Qt/CEF 候选 + `.venv`）、`electron/`（Electron 候选 + `node_modules`） | 嵌入浏览器技术选型的 POC。结论已定（Electron 全通）并写入 `docs/POC报告-嵌入浏览器与CDP.md`，报告明说脚本都在、随时可重建。 |
| `ui.bak.20260924_003841/` | V2 重构前的整个 `ui/`（含 `node_modules`），367MB | UI 从旧结构重写为「Electron 外壳 + Vue3 + Naive UI」前的整目录备份，已被下面那个更新的备份取代。 |
| `ui.bak.p0_20260924_181359/` | P0 批次改动前的整个 `ui/`（含 `node_modules`），466MB | `docs/前端UI优化方案.md` P0 批次动手前的整目录备份；P0/P1/P2 已全部实施并逐张验收截图，此备份已无回滚价值。 |

## 注意：项目已无 UI 回滚备份

项目**没有 git**，此前 `ui.bak.*` 是改动界面时唯一的回滚手段。2026-09-24 两个 `ui.bak.*`
已按用户确认归档到本目录（现位于 `archive/ui.bak.*`，内容完整未删）。若要回滚，从这里取回即可：

```powershell
# 把某个备份还原回项目根（会覆盖当前 ui/，先自行确认）
Move-Item archive\ui.bak.p0_20260924_181359 ui.bak.restore -Force
```

## 另一个归档区：`legacy/`

项目根还有一个 `legacy/`（上一轮整理建立），放着 2026-09-23 前的唯一实现 `demo.py`
及两个备份。它**保留原位**是因为 `tools/test_storage.py` 仍 import 它做回归对照，
移动会导致那条测试失败——需要连同改一行路径，属于代码改动，本轮未做。

## 注意：三处回退分支指向了本目录

整理时发现代码里仍有**回退型引用**（主路径优先，这些只是兜底，缺失时静默跳过、不会报错）：

1. `adapters/browser.py::find_chromium()` — `browsers/` 下找不到 chromium 时，回退到 `Chrome/chrome.exe`。现已归档该目录，此分支实际失效。
2. `core/services/download_service.py::_legacy_txt_list()` — 数据库清单为空时读 `DownloadList.txt`。数据库现有清单，不会触发。
3. `core/storage.py::import_legacy()` — 首次初始化时从 `config.ini`/`config.json` 导入。库已迁移完成并打了 `migrated_from` 标记，不会再调用。

**下一步建议**：确认不再需要回退后，删掉这三处分支，让主路径成为唯一路径——保留不会出错的死分支，长期只会增加理解成本。
