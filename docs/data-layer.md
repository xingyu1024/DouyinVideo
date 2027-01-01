# 数据层

> 库文件：`config/config.db`（SQLite，WAL 模式，schema v4，已 gitignore——含明文 cookie）。
> 字段级明细（类型/约束/索引/行数/样例）由 `tools/export_db_doc.py` 从真实库现读生成，
> 见 [database.md](database.md)。**改库后重跑该脚本刷新，不要手改那份文档。**
> 本文讲表职责、行为契约与迁移规则。

## 代码分层与文件位置

业务代码只从 `core.storage` 导入 `ConfigDB`、`get_db` 与公开常量；包门面保持稳定，
内部按职责拆分：

| 文件 | 职责 |
|---|---|
| `core/storage/constants.py` | schema、表结构、设置/命名规则 spec 与纯函数 |
| `core/storage/connection.py` | SQLite 连接包装与并发预取游标 |
| `core/storage/db.py` | `ConfigDB` 基类、事务、迁移与各职责 mixin 组合 |
| `core/storage/settings.py` | 命名规则与下载设置 |
| `core/storage/cookies.py` | cookie 存储、解析与登录态判定 |
| `core/storage/download_list.py` | 下载清单增删改查 |
| `core/storage/authors.py` | 主页档案与改名履历 |
| `core/storage/records.py` | 下载记录与任务历史 |

## 1. 表一览

| 表 | 职责 | 一条记录代表 |
|---|---|---|
| `meta` | schema 版本、建库时间、迁移来源、账号昵称与头像直链（`account_nickname` / `account_avatar`，同写同清，D110） | 一个键值对 |
| `download_settings` | 全局设置，单行（id 恒为 1） | — |
| `name_rule` | 文件名模板，单行（id 恒为 1） | — |
| `cookies` | 浏览器 cookie（供下载器带登录态） | 一条 cookie，`(name, domain, path)` 唯一 |
| `download_list` | 下载清单（待办） | 一条待下载链接 |
| `author` | 主页档案（资产台账），界面「主页清单」读这张表 | 一位作者，主键来源 `sec_uid` |
| `author_nickname_history` | 昵称改名履历 | 一次改名 |
| `download_record` | 下载记录，**作品级全局去重表** | 一个落盘文件（含失败） |
| `task_run` | 任务历史 | 一次任务 |

`author` 与 `download_list` 是**两个概念**：清单删了不代表作者不跟了，反之亦然；
清单行用可空外键 `author_id` 关联档案。合集链接挂不到单一作者上，这也是不分合并表的原因。

## 2. 为什么是 SQLite（原 ini/json 的坑，摘要）

单一数据源、cookie 结构化存储、事务并发、程序根与数据根分开解析
（`core.paths.APP_ROOT` / `core.paths.DATA_ROOT`）。
一次性坑已收进 [pitfalls.md](pitfalls.md)；旧配置文件（config.ini / config.json）已随归档目录一并清除。

## 3. 行为契约（改代码前必读）

### 3.1 WAL 模式
- 备份用 `ConfigDB.backup_to(path)`，**不要 `cp` 主文件**——未 checkpoint 的数据只在
  `-wal` 里，直接复制拿到的是旧快照（曾把 409 条记录读成 226 条）。
- `close()` 时自动 `PRAGMA wal_checkpoint(TRUNCATE)`。
- 读真实库数字必须通过 `ConfigDB`，不要裸 sqlite3 连主文件。

### 3.2 改表不重建库
新增列走 `_ensure_columns` 原地 `ALTER TABLE ADD COLUMN` + 新表 `CREATE TABLE IF NOT EXISTS`，
保住 cookie 与设置。反例教训：`download_list.list_type` 的 CHECK 约束写进了表结构，
想放宽就得重建表——所以 `download_record.media_type` 的合法值改用 Python 常量
`RECORD_MEDIA_TYPES` 白名单管理，**不再写 CHECK**。老 CHECK（含 `like`）保持原样，已结案不处理。

### 3.3 计数字段口径
| 字段 | 口径 |
|---|---|
| `author.total_works` / `video_count` / `image_count` | **最近一次采集**的覆盖写（滚动到底才拿得全，累加会失真） |
| `author.downloaded_count` | **累计**、按 `aweme_id` 去重（一个作品可能产出视频+封面+txt 三个文件，只算 1）；只在"本次真下了文件"时增量，**新建档案那一刻**按 `download_record` 回填一次；异常中止的任务即使不覆盖 `video_count`/`image_count`，也会把已成功落盘的作品补记进累计数（`_commit_downloaded_only`） |
| `task_run.*_count` / `total_bytes` | **本次**：`_begin_task_run` 拍 `pool.stats` 基线快照，`_end_task_run` 取差值——`pool.stats` 是进程累计值，直接用会把上一条任务算进来 |

`total_count = success_count + failed_count + skipped_count`：被用户中途取消的文件
既不算失败也不计入 `total_count`（`DownloadResult.cancelled`，见决策记录 D52），
任务状态本身已经是 `cancelled`，所以库里不需要再存一列取消数。

回填匹配逐条判断：记录里有 `sec_uid` 只认 `sec_uid`（同名不同人不串）；
老数据 `author_sec_uid` 为空串才退化按昵称匹配。

**`task_run.resumed_from`（D134，2026-10-17 追加列，走 `EXTRA_COLUMNS` + `_ensure_columns`
原地 `ALTER TABLE ADD COLUMN`，不重建表）**：这条 run 是继续哪一条 run 的，`NULL` = 原生任务。
续跑（`POST /api/tasks/resume`）校验通过后产生**新行**，`resumed_from` 指向旧行（R5：
任务历史是流水账，D44）。**刻意不设外键**：`ALTER ADD COLUMN` 带 `REFERENCES` 受 SQLite
限制，删父行时的处理走代码（见 §3.6）。续跑的诚实定义 = 重新采集 + 作品级去重跳过 +
失败作品自动重试（R2），采集成本重付、下载成本不重付；崩溃/被杀留下的 `running` 行在
`ApiApp.boot()` 时由 `finish_orphan_task_runs()` 结算成 `cancelled`（可续，幂等）。

### 3.4 去重语义（download_record 的核心价值）
判断"下过没有" = 库里是否存在该 `aweme_id` 的**成功主媒体记录**。
- 主媒体：视频本体（`kind=video`）、图集首图（`is_primary=True`）。只下到封面或音乐**不算**下过；
- 这份口径在库里有一份同名表：`core/storage/constants.py::PRIMARY_MEDIA_TYPES`
  = `("video", "image_album")`（图集第 2 张起记 `image`，见
  `download_service/records.py::_media_type_of`）。
  主闸门 `downloaded_aweme_ids()` 的 SQL 除 `status='success'` 外**必须带上
  `AND media_type IN (...)`**：附属产物成功入库时同样是 success 行，少了这一道，
  一部作品因为附带下一张封面成功就再也不会被采第二遍（D10）；
- `media_type` 合法值：`video` / `image_album` / `image` / `music` / `cover` / `avatar`；
- 写库时白名单外的值**直接报错**（`add_download_record` 抛 `ValueError`），不再静默改写成
  `video` / `success`——错数据看着一切正常，只能靠猜才能发现。调用方是
  `download_service.records::_write_record`，它把异常记成一条 warn，不影响下载结果本身。
  下载任务的 kind 另有一份更短的白名单 `core.domain.DOWNLOAD_KINDS`（比这张表少
  `image_album`），两者的关系由 `tests/test_record.py`【9】钉住，只改一边就会红；
- 失败也记（`status=failed` + `error_message`），但只有 `success` 主媒体记录进"已下载"集合；
- `UNIQUE (aweme_id, file_path)`：同一作品主媒体一条，图集多张图各一条；
- **`file_path` 存的是相对数据根的串**（如 `video\主页\某人\x.mp4`），数据根以外的
  绝对覆写位置才存绝对路径。写入侧拿到的是绝对路径，落库前由
  `core.paths.to_data_relative()` 转回去——格式变了这条 UNIQUE 键就会把同一作品记成两行；
  **改名不回写这一列**（§5「只改目录名」），所以老记录的路径停在下载当时的目录名，
  主播一改名就集体指向已不存在的目录。读取侧靠 `record_paths.py::PathResolver`
  按档案当前 `folder_name` 回退解析（architecture.md §5），历史脏数据由
  `tools/repair_record_paths.py` 按同一份结果批量回写；两者都只换目录段、不碰文件名，
  因此不动 `title`、也不改 `(aweme_id, file_path)` 这条唯一键的语义；
- 文件级 `skip_existing` 是第二道闸门（文件被手动删除时重新下载），两道闸门并存。
  注意主闸门 `downloaded_aweme_ids()` 的判据里**没有路径**，所以改保存根不会引发整批重下。
- **画质升级重采（D126）**：开了「最佳画质」时，主闸门再加一道**画质维度**——命中"已下过"之后，
  只有本次解析到的分辨率（`MediaItem.height`）**高于**库里该作品已下到的最高值
  （`downloaded_video_heights()`，只认 `media_type='video'` 的 success 行）才放行重下，并给这条
  视频任务打 `overwrite` 标记**绕过文件级那道闸**（否则文件层会按"文件在"顶回 `skipped`，见 N73）。
  - 只在 `force_best_quality` 开时才升；**关着绝不覆盖**（否则会用默认档盖掉已下的高清 = 降级）。
  - **只对视频生效，图集不升**：图集只记首图高度、多张语义模糊，继续走纯 `aweme_id` 去重。
  - 落库靠既有 `ON CONFLICT (aweme_id, file_path) DO UPDATE SET height,file_size,width...`：默认模板
    不含分辨率 → 同一 `file_path` → 就地刷高度，下次 `MAX(height)` 已等于本次 → **幂等**；模板带
    `%resolutionHeight%` → 新 `file_path` → 插新行，旧低画质行与文件**并存、不自动清理**（保守、可回退）。
  - 升级项**不计入 `_skipped_aweme_count`**（它是真下了文件，只是覆盖旧的），另发一句升级日志。

### 3.5 并发访问
多线程共用一个 sqlite 连接时 cursor 是惰性的，execute 与 fetchone 之间被插队会拿到 None
（libsqlite3 serialized 模式挡不住 Python 层）。因此：
- **一律走 `ConfigDB.conn`**（返回 `_GuardedConnection`：持锁内立刻预取成 `_PrefetchedCursor`），
  不要持有裸连接 `db._conn`；写事务 `tx()` 用同一把可重入锁。
- `_PrefetchedCursor` 的 `fetchone/fetchmany/fetchall/__iter__` 都从**当前读取位置**继续
  （`__iter__` 早先从头重放，取过一行再 for 会拿到重复数据）。
- **一批记录要一次写完**：`add_download_records(rows)` 一个事务 `executemany`。
  逐个 `add_download_record` 是逐个 COMMIT，WAL 下每个文件都要落一次盘；
  采集层（`_collect_downloaded`）拿到的本来就是整批结果，所以走批量那个。
  两者共用同一条 INSERT（`_INSERT_RECORD_SQL`）与同一份校验（`record_params`），
  白名单违规照旧抛 `ValueError`，不静默跳过。
- 不要同时开多个实例跑批量下载（cookie 写入会争抢）。

### 3.6 删除约定
- 删作者档案：只删记录，磁盘文件一律不动；`download_record` 保留（全局去重表），
  重新添加时按记录回填计数；`download_list` 行保留仅解除 `author_id` 关联。
- 删任务历史：把关联 `download_record.task_run_id` 置空，不删作品记录；
  **子的 `resumed_from` 一并置空**（`UPDATE task_run SET resumed_from = NULL
  WHERE resumed_from = ?`，D134）——父行没了"续自谁"就悬空，而该列刻意不设外键，
  只能走代码，与 `task_run_id` 置空同一口径。
- 清空/删除类接口同口径；单条删除不二次确认，清空类弹确认框。

### 3.7 两个时间字段与列表排序（download_record）
| 字段 | 口径 |
|---|---|
| `published_at` | **作品发布**时间，`'YYYY-MM-DD HH:MM:SS'`，取作品数据的 `create_time`（unix 秒）本地化。空 = 未知 |
| `downloaded_at` | **落盘完成**时间，写库时 `now()` |

- `published_at` 刻意**不借** `name_rule.datetime_format`：那是文件名模板（默认不带分隔符、
  也不含秒），拿去排序会乱；这里固定一种**字典序即时间序**的格式。
- 老记录没有 `published_at`，**下次采集命中同一作品时回填真值**：跳过分支
  （`skip_existing` 判定"已下过"）顺手调 `fill_missing_published_at()`，只填空值、
  不覆盖已有；所以回填不需要重下文件。回填条数用更新前 `COUNT` 取，
  `executemany` 的 rowcount 不可信，`_GuardedConnection` 也没有 `total_changes`。
- 排序入口唯一：`ConfigDB.RECORD_SORT_FIELDS`（`published` / `downloaded`）与
  `RECORD_SORT_DIRS`（`asc` / `desc`）**两份**白名单，`get_download_records(order=…,
  direction=…)` 与 `GET /api/records?order=&dir=` 只认这些键，**脏值回落默认档**
  （`downloaded` + `desc`）——UI 传的排序串永远不进 SQL 拼接。原先是一份
  `RECORD_SORTS` 把「字段 + 方向」写死成两档 DESC，界面要正序就得加键，故拆开。
- 「按主播筛选」以 `author_sec_uid` 为键（昵称改过也算同一个人）。`author_sec_uid`
  是空串的老数据（早期建档失败那批）退化成按 `author_name` 认，这两条分支**不能合并**：
  uid 为空时若写成 `author_sec_uid = '' OR …`，会把库里所有老数据一锅端，而不是只挑出
  这位主播的（`test_record.py` [10] 守着这条）。选项来自 `list_record_authors()`
  （`GET /api/records/filters`），按 (sec_uid, 昵称) 归并带条数——同一个人改过名会分成
  两行，这是故意的：筛选项得跟表里显示的名字对得上。主播与 `task_run_id` 两个维度可
  **叠加**，`download_record_count()` 必须吃同一套过滤条件，否则界面算出的页数与实际
  能翻到的行数对不上。分页接口把生效中的筛选与排序**回显**出去：界面 store 是整份替换
  `data.records` 的，不回显就等于每翻一次页把用户选的档位清掉。

## 4. 文件名模板（name_rule，6 项）

| 键 | 默认 | 说明 |
|---|---|---|
| `video_name` | `%authorName_%desc_%id` | 视频/封面/描述 txt 共用（扩展名区分，模板勿以 `.mp4` 结尾） |
| `image_album_name` | `%authorName_%desc_%id` | 图集子目录名 |
| `image_name` | `%basename` | 图集内单图 |
| `avatar_name` | `%authorName` | 允许固定名（如 `avatar`），昵称改了也不会重下头像 |
| `desc_length` | 50 | `%desc` 截断长度（1~200） |
| `datetime_format` | `%Y%m%d%H%M%S` | `%createTime` 的 strftime 格式 |

占位符：`%authorName` `%desc` `%createTime` `%resolutionWidth` `%resolutionHeight` `%ratio` `%basename` `%id`。

校验入口唯一：`core/naming.check_template` / `check_name_rule`——
**错误 = 拒绝保存**（空模板、渲染后空串、需区分的模板不含占位符、desc_length 越界、格式含路径分隔符）；
**警告 = 允许但提示覆盖风险**（有占位符但不含 `%id`/`%createTime`/`%basename`）。
预览：`preview_template(key, template, ext)`。

## 5. 昵称改名流程（author_service.AuthorRegistry）

改名必须走 `rename_author()`，顺序不能反：**① 先改磁盘目录 → ② 落库 → ③ 写履历**。
目录没改成而库先改了，会出现"文件在旧目录、程序以为在新目录"。

- 搜索根目录是**多根**的：覆写过 `save_dir` 的档案，旧目录可能在别处（`rename_author_dirs()`）。
  相对根一律按**数据根**解析（`core.paths.data_path()`），不按当前工作目录；
- 目标目录已存在时**合并、不覆盖**（同名文件保留磁盘已有那份）；
- **只改目录名，不改已下载文件名**：`%authorName` 取作品数据自带的昵称，
  目录取档案 `folder_name`——反过来强制跟随会让去重失效、整批重下；
- **用户不存在的主播自动停用**：检测更新/采集/加入清单遇到页面明确提示 `用户不存在`
  时，`_mark_author_error()` 在写 `last_error` 的同时把 `author.enabled` 置 0（日志说清
  「已标记为停用」）；普通解析失败、风控或断连等不确定错误不改 `enabled`。停用档案
  默认不进入「检测更新 / 采集全部」整批任务（单独点检查一位也会直接跳过并提示），仍可在
  清单里查看原因并重新启用。`AUTHOR_FILTERS["failed"]` 只收 `enabled = 1` 的错误行，
  `disabled` 档收 `enabled = 0`，同一条「用户不存在」停用行不会再同时算进失败档。
- **改名同步记录表主播名**：`apply_nickname_change()` 同时把该档案（按 `author_sec_uid`）
  的 `download_record.author_name` 同步成新名，记录页与按主播筛选不再停在旧名。
- **同样也不回写 `download_record.file_path`**：改名只搬磁盘目录、更新 `author.folder_name`
  并写履历，`apply_nickname_change()`（§3 的 `core/storage/authors.py`）只同步
  `author_name`、**没有** UPDATE `download_record.file_path`。所以这条流程走完，
  历史记录的路径全部停在旧目录名上（D140 / N84）。
  这是长期存在的口径、不是要补的写入步骤：文件名与路径格式一旦跟着改，
  `(aweme_id, file_path)` 唯一键与 `skip_existing` 都要重算。改由**读取侧**兜：
  `/api/records` / `/api/media` / `/api/open` 共用 `PathResolver` 回退解析（architecture.md §5），
  已有脏库用 `tools/repair_record_paths.py --db <config.db> --apply` 一次性回写
  （默认只演练、写前 `ConfigDB.backup_to()` 备份、写走 `ConfigDB.conn`、`UPDATE OR IGNORE`
  防唯一键冲突）。两者用的是同一份解析结果，界面看到的与落库的必然是同一个路径。
- 新下载文件必须落进新目录（目录一路传下去，不按作品自带昵称现算，否则旧目录被重建）。
- **覆写目录在写库前过一道校验**（`app/api/handler.py` 走 `core.paths.save_dir_error`，
  与全局设置同一套）：这一格会变出一个可预览的根（`_save_roots()` 按档案收），
  所以盘根、数据根或程序目录的上级、已有同名文件一律拒；**空串是"跟随全局"，放行**，
  认不出地址时不退回默认值。改的只是"以后的落点"，已有文件不搬，这句要写进日志。
  见决策记录 D117。
- **那份"可预览的根"名单是缓存的**（`app/api/app.py::_save_roots()`，`SAVE_ROOTS_TTL` 5 秒）：
  `/api/media` 每帧都要过一遍名单、媒体库滚一轮就是几十次，而每次都要读设置项 + 全表扫
  `author` 的覆写目录。三条口径（D122 / N66）：**改过保存位置的写入路径负责显式失效**
  （`/api/settings`、`/api/settings/batch`、主播覆写目录三处各叫一声 `invalidate_save_roots()`，
  这才是确定性的那一路），TTL 只兜"从命令行或别的进程直接改了库"那一种；命中时返回的是
  **新列表**，因为上层 `_open_roots()` 会往上 append 日志目录 —— 把缓存本体交出去，
  等于每点一次「打开目录」就多放行一个根；计时用 `time.monotonic()`，改系统时间不会把它
  提前失效或永久续命。测试从外面改 `DATA_ROOT` 时，patch 之后与恢复之后都要叫一声失效。

## 6. 设置项（download_settings，22 项）

由 `core/storage/constants.py::SETTING_SPECS` 驱动：每项包含类型、默认值、范围、中文标签与
说明；新增设置时在 `SETTING_SPECS` 加一行、在 `SETTING_GROUPS` 登记分组，建表、迁移、读写、
范围校验、CLI 展示与界面标签自动跟上（标签不再另维护一份 `SETTING_LABELS`）。
`ConfigDB.save_download_settings()` 在存储层统一调用 `setting_error`，CLI/tools 也无法绕过
`save_dir` / `log_dir` 校验。`get_name_rule()` 逐键取值，缺列的键退回默认。

| 分组 | 键（默认 / 范围） |
|---|---|
| 下载内容 | `user_avatar_download` `video_cover_download` `video_music_download` `video_desc_download` `image_music_download` `image_desc_download`（均 0/1，默认 0） |
| 采集策略 | `quick_download` `frontpage_only` `force_best_quality`（0/1） `skip_existing`(1) `scroll_wait`(5, 1~60)（曾经的 `prefer_h264` 已在 D125 下线，UI 与读写两侧都不再出现） |
| 并发与网络 | `thread_count`(4, 1~32) `request_timeout`(60, 5~600) `retry_count`(3, 0~10) `chunk_size_kb`(64, 8~4096) `min_file_size_kb`(1, 0~10240) |
| 路径与浏览器 | `save_dir`(`video`) `init_url`(空) `headless`(0) |
| 日志 | `log_level`(INFO，写错直接拒绝) `log_dir`(`video/Log`) `log_keep_days`(**30**, 0=不清理, 0~365) |

两处口径要单拎出来说：

- **`min_file_size_kb` 的 0 是真的 0**（=不按大小判异常）。阈值只加在主媒体上，
  附属的封面 / 音乐 / 图集其余张固定 `min_size=0`；`adapters/fetcher.py` 撞到小于
  阈值的响应会删掉半成品、记一句「文件异常，仅 N 字节」再换 CDN 重试。
  以前读到 0 会被 `or 1` 抬回 1，界面上把这一项调到底等于没调。
- **`save_dir` / `log_dir` 在写库前过 `core.paths.save_dir_error`**：这两个根直接决定
  读取侧（`/api/media`、打开目录）的放行范围，所以盘根、程序或数据目录的上级、
  已有同名文件一律拒（决策记录 D117）。

单项写库 `POST /api/settings`；整组一次提交 `POST /api/settings/batch`
（任一项非法则整批拒绝，避免"存了一半"）。文件名模板同理，单项 `POST /api/name-rule`、
整批 `POST /api/name-rule/batch`。

### `log_keep_days` 与清理范围

`adapters/file_log.py::clean_logs(keep_days, dir)` 早于每次运行头（`app/container.py`）
执行，删的是**两类**文件：

- 运行日志 `YYYYMMDD_HHMMSS_<run_name>.log`（一次运行一份，界面日志列表就是它撑起来的）；
- 按天汇总 `YYYY-MM-DD.log`（当天所有运行的汇总）。

过去只认前者，于是即便用户设了保留天数，按天汇总仍然无限增长。
默认值从 **0（永久）改成 30 天**：0 会让界面那个日志文件选择器无限变长。
**注意**：这是**建库默认值**，已经存在的库读的是自己那份设置（老库仍是 0 = 永久），
想开清理要在「设置 → 日志」里改。

## 7. schema 版本史（摘要）

| 版本 | 内容 |
|---|---|
| v1 | 初始：meta / name_rule / download_settings / cookies / download_list（从 config.ini + config.json 迁移而来） |
| v2 | 设置 spec 化补列（并发/网络/日志分组） |
| v3 | `author` + `author_nickname_history` + `download_list.author_id`；`name_rule.avatar_name` |
| v4 | `download_record` + `task_run`（去重与任务历史） |
| v4 后补列 | `author.save_dir`（保存位置覆写）、`download_settings.prefer_h264`（**已在 D125 下线**：列仍在老库里，读写两侧按 `SETTING_SPECS` 名单自动忽略，无迁移）、`download_record.published_at`（作品发布时间） |
| v4 后补列（2026-10-17） | `task_run.resumed_from`（断点续传：续跑新行指向旧行，不设外键，删父行时代码置空，见 §3.3 / §3.6；schema 版本号不变，仍按 v4 口径原地升级） |

每次迁移只新增不重建；迁移前备份（`config.db.bak.*`），并在日志里列受影响条目。

旧 `config.ini` / `config/config.json` 已废弃，初始化时只创建和维护当前 SQLite
schema，不再读取或导入旧配置文件。相关历史决策见 `docs/decisions.md`。
