# 测试指南

> 测试套件、运行方式与验证流程的权威说明。
> 测试项数只在**本文件**维护一份，别到处抄。

## 概览

**现役 24 个套件**。本机实测有三种口径，项数各不相同，别拿一个当另一个用：

| 跑法 | 套件 | 项数 | 跳过 | 说明 |
|---|---|---|---|---|
| 沙箱全量（本机） | 24 | 2328 | 5 | 2026-12-19 实测（e2e 按 `--skip-browser` 口径）：2073 + 16 + 239 |
| `--skip-electron`（新建空沙箱） | 22 | 2073 | 1 | 2026-12-19 本机实测：通过 2073 / 跳过 1 |
| `--skip-electron`（CI） | 22 | 未在本轮实测 | — | 本机同命令 2073；runner 上 `test_save_root` / `test_storage` 各多跳 1 项 |

「跳过」从哪来：`test_save_root` 1（仓库里那份开发库不在场）+ `test_storage` 1（空库）
+ `test_ui_e2e` 自己的 2 项（缺失文件、图集预览，随种子数据可能是 3）。所以**用新建空沙箱**
跑 `--skip-electron` 时是 2 项跳过；在本机工作树上（开发库在场）`test_save_root` 那条实跑，
跳过归 0、通过数 +1 —— 1965 与 1964 的差就是这个，不是两套口径。

**套件数与项数只在本节与下面清单维护**，README / [ci-release.md](ci-release.md) / 工作流都不再抄：
它们原来抄的那两份（1727 / 1864）是 `7c994b1` 时代的快照，比现在少是后来落的守卫，不是回归。

全部离线可跑（下载 / 服务端测试起本地 HTTP，e2e 真起 Electron）。

## 运行

一条命令跑全部：

```bash
.venv/Scripts/python.exe tests/run_tests.py            # 全跑，按套件汇总，红绿看退出码
.venv/Scripts/python.exe tests/run_tests.py storage    # 只跑文件名含关键词的套件
.venv/Scripts/python.exe tests/run_tests.py --skip-node      # 跳过 8 个要 node 的套件（剩 16）
.venv/Scripts/python.exe tests/run_tests.py --skip-electron  # 只跳过 2 个起 Electron 的（剩 22）
.venv/Scripts/python.exe tests/run_tests.py --jobs 4         # 并行跑（默认串行）
.venv/Scripts/python.exe tests/run_tests.py --skip-electron --json-summary  # 末尾输出 JSON 汇总，供文档/CI 生成项数表
uv run --with coverage python tests/run_tests.py --skip-electron --coverage  # 子进程逐个套 coverage
uv run --with coverage coverage combine && uv run --with coverage coverage report -m
```

CI 里除 `--skip-electron` 全量回归外，还跑一条纯 Node/源码层的 headless 冒烟
（`kernel_launch` / `stores` / `ui_style`，覆盖协议白名单、IPC/Cookie 守卫与前端源码守卫），
并用 `--coverage` 让每个套件各自在 `coverage run --parallel-mode` 下执行，再 `coverage combine`
输出完整报告（先做可观测，基线稳定后再加 `--fail-under`）。

**解释器要选对**，但"不能用裸 `python`"只对**本机**成立：本机 PATH 上的 `python` 是系统
解释器，没装 playwright / requests：`--skip-electron` 那 22 套里 **7 套**在 import 阶段
就退出（`browser` / `cli` / `downloader` / `logging` / `paths` / `record_paths` /
`server`）；跑全量则红 **8 套**，多的那套是 `test_ui_e2e` —— 它自己起得来，但外壳用
当前解释器拉内核，探针那一项会失败。
两种正确写法：

- 本机（Windows）：`.venv/Scripts/python.exe tests/run_tests.py`
- 覆盖率（可选）：`uv run --with coverage python tests/run_tests.py --skip-electron --coverage && uv run --with coverage coverage combine && uv run --with coverage coverage report -m`
- CI / 干净检出：`uv run python tests/run_tests.py` —— `uv` 会按 `pyproject.toml`
  与 `uv.lock` 建好 `.venv` 并装齐依赖，所以它不是"裸 python"那条路。
  `.github/workflows/tests.yml` 用的就是这条。

聚合器起跑前会探一次依赖，缺了就先把"你用的是哪个解释器"打在最前面 —— 否则那几行
只会显示「未识别到结果行（按失败处理）」，看着像套件坏了。

`run_tests.py` 只认各套件收尾那行「结果：通过 N，失败 M」——认不出就按失败处理，
不会静默显示成全绿（子进程按 UTF-8 输出，收尾行才解析得到）。那行末尾的「跳过 K」
由 `testkit.skip()` 提供，出现时才显示：**跳过不等于通过**，数据不在场的那几项要
单独看得见，否则"通过 210"里混着 2 项没验，读的人以为全覆盖了。每行还会带上该套件
耗时，收尾汇总给出最慢的三个与总耗时，想知道"从哪儿省时间"不必自己掐表。**失败套件的回放不再只给「最后 6 行」**：先把它自己的 `[FAIL]` 行全列出来、再补结尾几行（异常与 traceback 在那儿）—— 实测 `test_ui_e2e` 偶发崩在一次 evaluate 上，那块traceback 会把 `[FAIL]` 行挤出窗口，汇总只说"红 1 个套件"，到底哪一项红得靠单独重跑猜。

## 套件清单

**现役 24 套**，下面每行开头的数字是**本机实测**项数（**只数通过**，合计 2328；另有跳过项不计入：`test_save_root` 1 /
`test_storage` 1 / `test_ui_e2e` 2。干净检出或空库上会明显少于这个数）。跑法与三种口径的差别见上面的概览表。数字变了就改这里
和概览表两处，别在别的文档里再抄一遍。

跑清单必须用**新建的空沙箱目录**（`DY_DATA_ROOT` 指过去，由套件自种；沙箱目录**复用**
会让几项"数据不在场就跳过"变成实跑，数就对不上，别拿旧目录量）。

```bash
.venv/Scripts/python.exe tests/test_storage.py         # 105   配置库（干净检出上空库那节计入跳过）+ 非法类型当场拒、拒绝后原值不被污染 + 设置校验下沉 + 流式导出
.venv/Scripts/python.exe tests/test_url_parser.py      #  47   链接识别（含 Markdown 链接目标 + 严格域名匹配 + 前后端识别一致性）
.venv/Scripts/python.exe tests/test_naming.py          #  52   文件名模板（非法模板要抛错，且拒了就不能把坏值写进去）
.venv/Scripts/python.exe tests/test_downloader.py      #  86   多线程下载（起本地 HTTP 服务；含在途 stats 推本次差值、传输截断判失败 + 重试/退避/429/续跑 + 全层架构边界）
.venv/Scripts/python.exe tests/test_service.py         # 220   采集模式编排（假浏览器，含主页批量 / 只加入清单 / 短链入口 / 单条走详情接口 / 断连自救 / 阈值 0 / 合集翻页推进 / 只读 SSR 那两条路的订阅开关范围 + 断点续传：停止落库 / 续跑去重与重试 / quick 早停抑制 / last_run 生命周期 + 收尾标题与界面词表同源 + 地址与页面不是同一人时不建档）
.venv/Scripts/python.exe tests/test_record.py          # 126   数据层去重（含只认主媒体）、任务历史与发布时间、类型白名单单源、排序四档与按主播筛选 + resumed_from 读写 / 孤儿结算幂等 / 删父置空 / 老库剥列补回
.venv/Scripts/python.exe tests/test_author.py          # 108   主页档案与改名（含主页身份闸：地址里的 sec_uid 压过页面其它用户节点）
.venv/Scripts/python.exe tests/test_server.py          # 443   内核 REST 接口（含静态/媒体/日志/打开目录的路径护栏 + 鉴权与跨源：空 token 拒、常量时间比、?token= 只两条、CORS 只回环回、令牌从 stdin 读的那四条读法 + 边界与资源上限：请求体 413、条数上界、socket 超时、64 个在途名额、拒答那记 503 每次都真送到（不被 RST 吞掉）、放行名单缓存、事件流断开分类、接管端口与导航白名单、对端中途走了只记一句 + 进度节流 + 记录筛选排序 + 收尾排空窗口 + 事件流首条真是历史补发、id 只增 + 断点续传：resume 路由四道校验 / end 事件 status 与 resume 增量字段 / state=stopped / /api/runs 回显 resumable + 续跑在日志里留一句 + bootstrap 的 modes 与 core 词表逐字一致）
.venv/Scripts/python.exe tests/test_cli.py             #  11   命令行参数拼装
.venv/Scripts/python.exe tests/test_logging.py         #  37   日志系统与日志清理（含命令行里的 token 打码、卸载之后再写一次看落没落盘）
.venv/Scripts/python.exe tests/test_paths.py           #  15   路径锚点：APP_ROOT / DATA_ROOT 各形态
.venv/Scripts/python.exe tests/test_save_root.py       #  27   保存根锚定：产物进数据根而不是 CWD，落库仍是相对串（对着真实库核对那节计入跳过 1 项）
.venv/Scripts/python.exe tests/test_fix_author_217.py  #  27   一次性订正脚本：只换目录段不动文件名 / 演练不写不搬 / 执行后记录·文件·统计·错误档案归位 / 同名不覆盖 / 幂等（2026-11-22 新增）
.venv/Scripts/python.exe tests/test_record_paths.py    #  45   改名后读取侧路径回退解析 + 一次性修复：多次改名 / renamed=0 / 目录合并 / 越界与后缀护栏 / 缓存失效 / 唯一键冲突（2026-11-21 新增）
.venv/Scripts/python.exe tests/test_data_root.py       #  44   外壳数据根判定：PORTABLE 标记决定四种走法（要 node）
.venv/Scripts/python.exe tests/test_kernel_launch.py   #  65   内核启动计划：源码态/打包态分叉怎么拼 argv + 接管断连那两层接线 + CDP 开关只许一处 + 外壳那半边（令牌走 stdin、IPC 认来源与导航边界、单实例、退出等收尾、编辑右键菜单与后台导航焦点归还）（要 node）
.venv/Scripts/python.exe tests/test_browser.py         # 109   浏览器适配器：三级回退选哪个 + 冻结态缺接管目标怎么报错 + 初始化失败回滚（按 attach 次数判"重试真走了初始化"）+ 响应缓冲只留 JSON + 接管目标按 URL 逐字认页面 + 惰性建连上锁 + 响应订阅按任务开关（暂停中建起来的连接不挂、断连重接按当下状态挂回）+ 页面求值超时与 is_alive 探活（page 关闭/无响应判死、失效后真正重连）
.venv/Scripts/python.exe tests/test_packaging.py       # 113   出包契约：builder 配置/脚本顺序/asar 与 resources 的目录名对得上 + 版本单源 + 溯源那条链（生成时机、两处拷贝、`build-info.json` 的名字与内核读的那层）+ 签名闸门的位置与三条入口 + node 一律解 Volta 转发器 + 中转产物保留期与发布成功后自删 + 两处 yarn 调用的 stderr 处理（N76）+ 应用图标一个文件三处接线、没被 ignore（要 node）
.venv/Scripts/python.exe tests/test_protocol_guard.py  #  16   外部协议拦截：douyin:// 之类不弹 Microsoft Store（要 Electron）
.venv/Scripts/python.exe tests/test_updater.py         # 296   自动更新：形态分档 + 版本比较 + 有无更新源 + 报错分类 + 下载进度与取消 + 界面接线（要 node）
.venv/Scripts/python.exe tests/test_ui_style.py        #  56   样式守卫：禁色值字面量 / 对比度 / 分层光效落点与常驻动画预算（要 node）
.venv/Scripts/python.exe tests/test_stores.py          #  57   前端 store：任务队列、SSE 重连与源码守卫（槽位身份要穿过 Vue 代理 / 日志末行 / cookie 指纹时机 / 预览「有音无画」）（纯读源码，不要 node；含「记录页类型列只读内核词表」正反 5 项）
.venv/Scripts/python.exe tests/test_preview.py         #  19   预览类型单源：图集代表行走弹窗，丢失文件不发预览；弹窗高度预算只许写一处、媒体按 `calc()` 封顶（要 node）
.venv/Scripts/python.exe tests/test_ui_e2e.py          # 239   界面端到端（真起 Electron；自带沙箱种子，读真实数据的那批空库时跳过；含断点续传两处入口的正反断言 + 收尾槽位 2.5s 退场 + 主播下拉截断提示的正反两侧 + 诊断区内存读数的正反 4 条 + 两栏版式 2 条）
```

**架构边界**（`core/` 不许依赖 `adapters/`、`app/` 与外部库）由 `test_downloader.py` 的
`[8] 架构边界` 守着，不是 `test_protocol_guard.py`——后者管的是外部协议拦截。

## e2e 注意事项

`test_protocol_guard.py` 与 `test_ui_e2e.py` 要真起 Electron 与图形环境，不进 CI，
按下面「改界面后四步验证」在本机跑。

`test_ui_e2e.py` 有一批用例读**数据根里那份 `config.db`** 的真实数据（行内采集按钮、修改弹窗、
最近下载、记录路径能不能还原），空库时它们跳过而不是失败，库里有主播和下载记录时会多出一批。
**2026-10-09 起这套种子由套件自己种**（`tests/suites/ui_e2e/seed.py`：3 位主播 / 90 条视频记录 /
1 条任务历史，且只在 `DY_DATA_ROOT` 设了、解析出的库真落在里面时动手，否则一个字节不碰库）。

e2e 的【3】内嵌浏览器要 `config/config.db` 里还留着登录态：掉登录时内核会等扫码 60 秒再超时，
那节连着后面的界面探针一起红。本机开发库掉登录时用 `.venv/Scripts/python.exe tests/test_ui_e2e.py --skip-browser`。

## 改界面后四步验证

```bash
cd ui && yarn build
.venv/Scripts/python.exe tools/ui_probe.py          # 逐页截图到 docs/images/ui-*.png，顺带报控制台错误
.venv/Scripts/python.exe tests/test_ui_style.py
.venv/Scripts/python.exe tests/test_ui_e2e.py
```
