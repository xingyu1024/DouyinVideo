# 文档索引

> 项目文档入口。文档按主题分为现役手册、工程记录与界面截图三部分；
> 文档与代码不一致时，以代码与测试为准。发现文档过期请同步更新。

## 现役手册

| 文档 | 内容 | 何时更新 |
|---|---|---|
| [architecture.md](architecture.md) | 分层与目录、端口契约、进程/线程模型、UI ↔ 内核接口、采集模式 | 增删接口、改线程模型、调整 `core/` 与 `adapters/` 边界 |
| [data-layer.md](data-layer.md) | 9 张表的职责与行为契约、计数与去重口径、文件名模板、改名流程、22 项设置、schema 版本史 | 加表加列、改统计口径、改去重规则、加设置项 |
| [database.md](database.md) | 自动生成的数据库结构（字段 / 约束 / 索引 / 行数 / 脱敏样例） | 不手改；改库后运行 `python tools/export_db_doc.py` 重新生成 |
| [ui.md](ui.md) | Electron + Vue 工程结构、五页信息架构、设计令牌、布局约定、内嵌浏览器与 Cookie 桥、测试锚点 | 加页面/组件、改布局或令牌、改交互约定 |
| [design-system.md](design-system.md) | 设计系统：方向契约、材质、颜色语义、排版、光效与动效预算、布局锚点 | 改设计语言本身（材质/字号/光效口径） |
| [operations.md](operations.md) | 运行环境、启动方式、日志、下载失败排查、诊断工具、启动失败速查、备份与自动更新 | 加工具、改启动方式、改更新行为、发现新的失效模式 |
| [testing.md](testing.md) | 测试套件清单、运行方式、e2e 注意事项、改界面后四步验证 | 增减套件、改测试口径；测试项数只在这里维护 |
| [ci-release.md](ci-release.md) | GitHub Actions 工作流、出包流程、签名闸门、Release 发布 | 改 workflow、改出包脚本或签名逻辑 |

## 工程记录

| 文档 | 内容 |
|---|---|
| [decisions.md](decisions.md) | 关键工程取舍及其原因（append-only，按 D 编号引用） |
| [pitfalls.md](pitfalls.md) | 已发生事故的现象、根因、修法与现状引用（按 N 编号引用） |

## 界面截图

[`images/`](images/) 保存界面各页面与交互态截图，由 `tools/ui_probe.py` 生成；README 与 `ui.md` 引用其中部分图片。

## 维护约定

- 改代码时同步更新受影响的手册：
  - 接口变化 → `architecture.md`；
  - 数据库变化 → `data-layer.md`，并重跑 `python tools/export_db_doc.py` 生成 `database.md`；
  - 界面变化 → `ui.md` / `design-system.md`；
  - 测试变化 → `testing.md`（测试项数只在此维护）；
  - 出包流程变化 → `ci-release.md`；
  - 做出取舍 → `decisions.md` 追加一行；踩坑 → `pitfalls.md` 追加一条。
- 引用代码写 `文件:行`，引用文档用相对链接。
- 文档中不得出现 Cookie 值、账号凭据或未脱敏的个人数据。
