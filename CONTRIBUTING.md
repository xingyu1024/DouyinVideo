# 贡献指南

感谢你愿意为 DouyinVideo 做出贡献！在提交 Issue 或 Pull Request 之前，请先阅读本指南。

## 行为准则

- 保持友善、尊重与建设性，针对问题本身讨论。
- 提交前先搜索已有 Issue 与 Pull Request，避免重复。
- 涉及界面截图、日志或数据库内容时，请先移除个人隐私信息（Cookie、账号凭据、真实作品链接等）。

## 报告问题

提交 Issue 时请尽量提供：

1. 使用的版本（设置页或日志中的版本号 / `git rev-parse --short HEAD`）；
2. 操作系统与运行方式（安装版 / 便携版 / 源码运行）；
3. 复现步骤、期望结果与实际结果；
4. 相关日志（默认位于 `video/Log/`），**提交前请删除或打码 Cookie、令牌与个人链接**；
5. 界面问题可附截图。

## 开发环境

```bash
git clone https://github.com/xingyu1024/DouyinVideo.git
cd DouyinVideo

# Python 依赖（含开发依赖）
uv sync

# 前端依赖
cd ui
corepack enable
corepack prepare yarn@4.18.1 --activate
yarn install
```

- Python ≥ 3.11，使用 `pyproject.toml` 与 `uv.lock` 管理依赖，不要手工改动锁文件。
- 前端只使用 yarn（`ui/yarn.lock`），不要引入 `package-lock.json`。
- 本机运行测试请使用 `.venv/Scripts/python.exe` 或 `uv run python`，不要使用未安装依赖的系统 `python`。

## 运行测试

```bash
# CI 口径：跳过需要图形环境的 Electron 套件
uv run python tests/run_tests.py --skip-electron

# 本机全量（含真实启动 Electron 的端到端套件）
.venv/Scripts/python.exe tests/run_tests.py
```

- 单独运行某个套件：`.venv/Scripts/python.exe tests/test_<name>.py`。
- 测试默认使用临时数据库与临时目录；需要沙箱数据根的套件请按 [docs/testing.md](docs/testing.md) 设置 `DY_DATA_ROOT`。
- 修改界面后请完成 [docs/testing.md](docs/testing.md) 中的「改界面后四步验证」。

## 代码约定

- 保持 `core/` 零外部 IO 依赖：不得在模块顶层 import `adapters/`、`app/`、`playwright`、`requests`、`rich` 等。
- 复用现有分层与模式：界面通过 `app/api` 与内核通信，业务逻辑放在 `core/`，具体 IO 放在 `adapters/`。
- 不新增未使用的依赖；提交前运行相关测试。
- 修改接口、数据库结构、界面或出包流程时，请同步更新 `docs/` 中对应的现役文档：
  - 接口变化 → `docs/architecture.md`；
  - 数据库变化 → `docs/data-layer.md`，并运行 `python tools/export_db_doc.py` 重新生成 `docs/database.md`；
  - 界面变化 → `docs/ui.md` / `docs/design-system.md`；
  - 测试套件变化 → `docs/testing.md`；
  - 出包流程变化 → `docs/ci-release.md`；
  - 做出取舍 → `docs/decisions.md` 追加一行；踩坑 → `docs/pitfalls.md` 追加一条。

## 提交 Pull Request

1. 从 `main` 创建分支，保持改动聚焦、提交信息清晰（推荐 `feat:` / `fix:` / `docs:` / `test:` / `refactor:` 前缀）。
2. 确保相关测试通过；界面改动请附上截图或说明验证步骤。
3. 在 PR 描述中说明改动目的、实现方式与验证结果。
4. 不要在提交中包含 `config/config.db`、`video/`、`build/`、`dist/`、`node_modules/` 等本地数据或构建产物。

## 安全说明

- `config/config.db` 保存明文登录 Cookie，属于敏感数据，禁止提交或公开。
- 发现安全问题时请通过 GitHub Security Advisory 私下报告，不要在公开 Issue 中披露细节。
