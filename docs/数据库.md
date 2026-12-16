<!-- 本文件由 tools/export_db_doc.py 自动生成，不要手改；改库后重新跑一遍即可。 -->

# 数据库说明

- 配置库：`config/config.db`（SQLite，WAL 模式），schema **v4**
- 生成时间：2026-12-15 19:28
- 共 9 张表：`author`、`author_nickname_history`、`cookies`、`download_list`、`download_record`、`download_settings`、`meta`、`name_rule`、`task_run`

## 总览

| 表 | 行数 | 用途 |
|---|---:|---|
| [`author`](#author) | 15 | 主页档案（作者） |
| [`author_nickname_history`](#author_nickname_history) | 0 | 昵称改名履历 |
| [`cookies`](#cookies) | 70 | 浏览器 Cookie（接管浏览器后同步进来，供下载器带登录态请求） |
| [`download_list`](#download_list) | 3 | 主页清单（下载任务列表） |
| [`download_record`](#download_record) | 2185 | 下载记录（作品级，全局去重表） |
| [`download_settings`](#download_settings) | 1 | 全局设置，单行表（id 恒为 1） |
| [`meta`](#meta) | 4 | 元信息键值对：schema 版本、建库时间、迁移来源等 |
| [`name_rule`](#name_rule) | 1 | 文件名模板，单行表（id 恒为 1） |
| [`task_run`](#task_run) | 33 | 任务历史（每次任务一行） |

## 使用约定（改库前必读）

- 库跑在 **WAL** 模式：备份用 `ConfigDB.backup_to(path)`，不要 `cp` 主文件；直接读主文件拿到的是未 checkpoint 的旧快照。
- 多线程访问必须走 `ConfigDB.conn`（`_GuardedConnection`），不要持有裸连接：共用连接时 cursor 是惰性的，execute 与 fetchone 之间被别的线程插队会拿到 None。
- 改表结构不要重建库：用 `_ensure_columns` + 新增表原地升级，保住 cookie 与设置。
- `downloaded_count` 是**累计**字段（按 aweme_id 去重），`video_count`/`image_count` 是**最近一次采集**的覆盖写（界面「采集数」列 = 这两项之和）；`total_works` **不是采集出来的**，它来自抖音主页 SSR 的 `aweme_count`，只在建档与昵称未变的同步里按计数覆盖，采集收尾不碰它——所以它跟上面三个字段允许对不上（主页计数会把审核中、仅自己可见、刚删还没回收的作品也算进去）。任务计数用 `task_run` 的基线差值，不要用 `pool.stats`（那是进程累计值）。
- 删除作者档案只删记录：磁盘文件一律不动，`download_record` 保留（它是全局去重表）。

---

## author

主页档案（作者）。以 `sec_uid` 为主键来源，界面「主页清单」读的就是这张表。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `sec_uid` | TEXT | NOT NULL | 抖音secUid，全局唯一，档案主键 |
| `user_id` | TEXT | 默认 `''` | 数字 uid |
| `short_id` | TEXT | 默认 `''` | 短号；抖音在无短号时会给字符串 "0"，按空处理 |
| `nickname` | TEXT | NOT NULL | 当前昵称 |
| `nickname_prev` | TEXT | 默认 `''` | 上一个昵称（改名前留痕） |
| `folder_name` | TEXT | 默认 `''` | 磁盘目录名，改名时随 `rename_author()` 同步挪目录 |
| `avatar_url` | TEXT | 默认 `''` | 头像地址 |
| `homepage_url` | TEXT | 默认 `''` | 主页链接，一律存展开后的长链（www.douyin.com/user/<sec_uid>）；老库里的短链会在下次采集时被替掉 |
| `canonical_url` | TEXT | 默认 `''` | 规范化后的主页链接（www.douyin.com/user/<sec_uid>） |
| `total_works` | INTEGER | NOT NULL；默认 `0` | 抖音主页 SSR 报的作品计数（aweme_count）；建档和昵称未变的同步时覆盖，采集收尾不写它，所以跟实际采到的条数允许对不上 |
| `video_count` | INTEGER | NOT NULL；默认 `0` | 最近一次采集中视频的个数（覆盖写） |
| `image_count` | INTEGER | NOT NULL；默认 `0` | 最近一次采集中图集的个数（覆盖写） |
| `downloaded_count` | INTEGER | NOT NULL；默认 `0` | 累计已下载作品数，按 aweme_id 去重；新建档案时按 download_record 回填 |
| `last_collect_at` | TEXT | — | 最近一次采集时间 |
| `last_error` | TEXT | — | 最近一次采集/下载的失败原因，成功时清空 |
| `enabled` | INTEGER | NOT NULL；默认 `1` | 是否启用：1 启用 / 0 停用 |
| `remark` | TEXT | 默认 `''` | 备注 |
| `sort_order` | INTEGER | NOT NULL；默认 `0` | 手动排序值，小者靠前 |
| `created_at` | TEXT | — | 建档时间 |
| `updated_at` | TEXT | — | 最近更新时间 |
| `save_dir` | TEXT | 默认 `''` | 保存位置覆写值；非空时优先，为空则按 全局save_dir/模式目录/folder_name 推导。改它不搬已有文件 |

索引：
- `CREATE INDEX idx_author_nickname ON author (nickname)`
- `CREATE INDEX idx_author_sort ON author (sort_order, id)`

当前 **15** 行。
> 改名必须走 `AuthorRegistry.rename_author()`：先改磁盘目录、再落库、最后写履历。

样例（前 3 行）：

| id | sec_uid | user_id | short_id | nickname | nickname_prev | folder_name | avatar_url | homepage_url | canonical_url | total_works | video_count | image_count | downloaded_count | last_collect_at | last_error | enabled | remark | sort_order | created_at | updated_at | save_dir |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 17 | MS4wLjABAAAAdEBnp92UYuqJKuElt6rev_RXxAeCW9pUTxDmaAK2CTOGzGE… | 3536475769551895 | （空串） | 一只妍 | （空串） | 一只妍 | https://p3-pc.douyinpic.com/img/aweme-avatar/tos-cn-avt-001… | https://www.douyin.com/user/MS4wLjABAAAAdEBnp92UYuqJKuElt6r… | https://www.douyin.com/user/MS4wLjABAAAAdEBnp92UYuqJKuElt6r… | 119 | 115 | 0 | 115 | 2026-10-07 04:00:42 | NULL | 1 | （空串） | 0 | 2026-10-04 20:23:14 | 2026-10-17 12:34:55 | （空串） |
| 18 | MS4wLjABAAAApsxb2y_kxJo1-suO8J6laCERk-21B4B4MqdN-CoIS26YemG… | 2390814150630660 | （空串） | 苏晚 | （空串） | 苏晚 | https://p3-pc.douyinpic.com/img/aweme-avatar/tos-cn-avt-001… | https://www.douyin.com/user/MS4wLjABAAAApsxb2y_kxJo1-suO8J6… | https://www.douyin.com/user/MS4wLjABAAAApsxb2y_kxJo1-suO8J6… | 33 | 27 | 2 | 29 | 2026-10-07 04:00:55 | NULL | 1 | （空串） | 0 | 2026-10-04 20:23:24 | 2026-10-17 12:34:59 | （空串） |
| 19 | MS4wLjABAAAAHZsqPkoFR1QTxblSD6V9an-_N9GeM3zl1QYlJWmeCrWXUg-… | 4171992539606925 | （空串） | 猫猫头 | （空串） | 猫猫头 | https://p3-pc.douyinpic.com/img/aweme-avatar/tos-cn-i-0813_… | https://www.douyin.com/user/MS4wLjABAAAAHZsqPkoFR1QTxblSD6V… | https://www.douyin.com/user/MS4wLjABAAAAHZsqPkoFR1QTxblSD6V… | 103 | 107 | 0 | 107 | 2026-10-07 04:01:15 | NULL | 1 | （空串） | 0 | 2026-10-04 20:23:59 | 2026-10-17 12:35:02 | （空串） |

## author_nickname_history

昵称改名履历。档案页的「改名履历」读这里。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `author_id` | INTEGER | NOT NULL | 关联 author(id)，作者删除时级联删除 |
| `old_name` | TEXT | — | 改名前昵称 |
| `new_name` | TEXT | — | 改名后昵称 |
| `old_folder` | TEXT | — | 改名前磁盘目录名 |
| `new_folder` | TEXT | — | 改名后磁盘目录名 |
| `renamed` | INTEGER | NOT NULL；默认 `0` | 是否真的发生了磁盘目录改名：1 是 / 0 仅改昵称 |
| `changed_at` | TEXT | — | 改名时间 |

索引：
- `CREATE INDEX idx_author_history ON author_nickname_history (author_id, id)`

当前 **0** 行。

## cookies

浏览器 Cookie（接管浏览器后同步进来，供下载器带登录态请求）。含登录凭据，本文档不展示任何 value。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `name` | TEXT | NOT NULL | cookie 名 |
| `value` | TEXT | NOT NULL | cookie 值（敏感，不展示） |
| `domain` | TEXT | — | 作用域域名 |
| `path` | TEXT | 默认 `'/'` | 作用域路径 |
| `expires` | REAL | — | 过期时间（Unix 秒，浮点） |
| `http_only` | INTEGER | 默认 `0` | HttpOnly 标记 |
| `secure` | INTEGER | 默认 `0` | Secure 标记 |
| `same_site` | TEXT | — | SameSite 属性 |
| `updated_at` | TEXT | — | 最近写入时间 |

表级约束：
- `UNIQUE (name, domain, path)`

当前 **70** 行。

## download_list

主页清单（下载任务列表）。界面「主页清单」页的数据源之一；建档成功的行通过 author_id 关联到 author。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `list_type` | TEXT | NOT NULL | 清单类型，CHECK 限定 home/like/collection；接口层已不再把 like 作为可选类型返回 |
| `url` | TEXT | NOT NULL | 主页链接（原样保存，可能是短链） |
| `remark` | TEXT | 默认 `''` | 备注（自动补录的行会写「未知类型（自动补录）」一类说明） |
| `enabled` | INTEGER | NOT NULL；默认 `1` | 是否启用 |
| `last_error` | TEXT | — | 最近一次失败原因，成功时清空 |
| `sort_order` | INTEGER | NOT NULL；默认 `0` | 手动排序值 |
| `created_at` | TEXT | — | 入清单时间 |
| `author_id` | INTEGER | — | 关联 author(id)；作者删除时置空（SET NULL），不随作者删除 |

表级约束：
- `UNIQUE (list_type, url)`

索引：
- `CREATE INDEX idx_download_list_type ON download_list (list_type, sort_order)`
- `CREATE INDEX idx_download_list_author ON download_list (author_id)`

当前 **3** 行。
> 删除作者档案时 download_list 行保留，仅解除关联。

样例（前 3 行）：

| id | list_type | url | remark | enabled | last_error | sort_order | created_at | author_id |
|---|---|---|---|---|---|---|---|---|
| 1 | home | https://www.douyin.com/user/MS4wLjABAAAAdEBnp92UYuqJKuElt6r… | 未知类型（自动补录） | 1 | 首页数据解析失败 | 0 | 2026-10-07 01:29:31 | NULL |
| 2 | home | https://www.douyin.com/user/MS4wLjABAAAAGNpyAmhfQr43z-YUdOI… | 未知类型（自动补录） | 1 | 首页数据解析失败 | 0 | 2026-10-07 01:30:03 | NULL |
| 3 | home | https://www.douyin.com/video/7702754573408641915?previous_p… | 未知类型（自动补录） | 1 | 作品数据解析失败（链接可能失效，或页面结构已变化） | 0 | 2026-11-01 19:30:16 | NULL |

## download_record

下载记录（作品级，全局去重表）。「下载记录」页的作品明细读这里；去重只看「成功的主媒体记录」。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `aweme_id` | TEXT | NOT NULL | 作品 id，去重的主键之一 |
| `author_sec_uid` | TEXT | 默认 `''` | 作者 secUid；早期建档失败那批老数据为空串，此时退化为按昵称匹配 |
| `author_name` | TEXT | 默认 `''` | 作者昵称（作品自带的） |
| `title` | TEXT | NOT NULL；默认 `''` | 作品描述 / 文件名 |
| `media_type` | TEXT | NOT NULL；默认 `'video'` | 媒体类型：video/image_album/image/music/cover/avatar |
| `file_path` | TEXT | NOT NULL；默认 `''` | 落盘相对路径 |
| `file_size` | INTEGER | NOT NULL；默认 `0` | 文件字节数 |
| `width` | INTEGER | NOT NULL；默认 `0` | 视频宽（图片为 0） |
| `height` | INTEGER | NOT NULL；默认 `0` | 视频高（图片为 0） |
| `status` | TEXT | NOT NULL；默认 `'success'` | success / failed 等状态 |
| `error_message` | TEXT | 默认 `''` | 失败原因 |
| `task_run_id` | INTEGER | — | 产生这条记录的任务，关联 task_run(id) |
| `downloaded_at` | TEXT | — | 下载完成时间 |
| `published_at` | TEXT | 默认 `''` | 作品发布时间（'YYYY-MM-DD HH:MM:SS'，可字典序排序）；空 = 未知，老记录在下次采集命中该作品时回填 |

表级约束：
- `UNIQUE (aweme_id, file_path)`

索引：
- `CREATE INDEX idx_dr_aweme  ON download_record (aweme_id)`
- `CREATE INDEX idx_dr_author ON download_record (author_sec_uid)`
- `CREATE INDEX idx_dr_time   ON download_record (downloaded_at DESC)`
- `CREATE INDEX idx_dr_run    ON download_record (task_run_id)`
- `CREATE INDEX idx_dr_published ON download_record (published_at DESC, id DESC)`
- `CREATE INDEX idx_dr_downloaded ON download_record (downloaded_at DESC, id DESC)`
- `CREATE INDEX idx_dr_media_published ON download_record (media_type, published_at DESC, id DESC)`
- `CREATE INDEX idx_dr_run_published ON download_record (task_run_id, published_at DESC, id DESC)`
- `CREATE INDEX idx_dr_author_published ON download_record (author_sec_uid, published_at DESC, id DESC)`
- `CREATE INDEX idx_dr_author_name ON download_record (author_name, published_at DESC, id DESC) WHERE author_sec_uid = ''`
- `CREATE INDEX idx_dr_author_pair ON download_record (author_sec_uid, author_name) WHERE author_name <> ''`

当前 **2185** 行。
> UNIQUE (aweme_id, file_path)：同一作品的主媒体只记一条，图集的多张图各记一条。

样例（前 3 行）：

| id | aweme_id | author_sec_uid | author_name | title | media_type | file_path | file_size | width | height | status | error_message | task_run_id | downloaded_at | published_at |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 603 | 7693121992950337487 | MS4wLjABAAAAotdAzVoVah8_pZPK0RIbLuETY2bLQL8BLpJumiZrYqMCxOk… | 七鸢 | 七鸢_来喽_7693121992950337487.mp4 | video | video\主页\七鸢\七鸢_来喽_7693121992950337487.mp4 | 1626112 | 2160 | 3840 | success | （空串） | 5 | 2026-10-07 01:30:26 | 2026-10-05 18:02:25 |
| 604 | 7693379828028598627 | MS4wLjABAAAAotdAzVoVah8_pZPK0RIbLuETY2bLQL8BLpJumiZrYqMCxOk… | 七鸢 | 七鸢_指哪变哪_7693379828028598627.mp4 | video | video\主页\七鸢\七鸢_指哪变哪_7693379828028598627.mp4 | 2584676 | 2160 | 3840 | success | （空串） | 5 | 2026-10-07 01:30:26 | 2026-10-06 10:42:58 |
| 605 | 7693077939420483048 | MS4wLjABAAAAotdAzVoVah8_pZPK0RIbLuETY2bLQL8BLpJumiZrYqMCxOk… | 七鸢 | owa6hyR7fEfYBT5BIVpAEsGJLpeAAEZADI2DA0~tplv-dy-aweme-images… | image_album | video\主页\七鸢\七鸢_#度假风穿搭_7693077939420483048\owa6hyR7fEfYBT5BI… | 950804 | 2160 | 2880 | success | （空串） | 5 | 2026-10-07 01:30:26 | 2026-10-05 15:11:28 |

## download_settings

全局设置，单行表（id 恒为 1）。设置页的全部项都落在这一行里。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 恒为 1（CHECK 约束） |
| `user_avatar_download` | INTEGER | NOT NULL；默认 `0` | 下载作者头像 |
| `video_cover_download` | INTEGER | NOT NULL；默认 `0` | 下载视频封面 |
| `video_music_download` | INTEGER | NOT NULL；默认 `0` | 下载视频音乐 |
| `video_desc_download` | INTEGER | NOT NULL；默认 `0` | 保存视频描述 |
| `image_music_download` | INTEGER | NOT NULL；默认 `0` | 下载图集音乐 |
| `image_desc_download` | INTEGER | NOT NULL；默认 `0` | 保存图集描述 |
| `quick_download` | INTEGER | NOT NULL；默认 `0` | 快速下载 |
| `frontpage_only` | INTEGER | NOT NULL；默认 `0` | 仅主页作品 |
| `force_best_quality` | INTEGER | NOT NULL；默认 `0` | 强制最高画质 |
| `prefer_h264` | INTEGER | NOT NULL；默认 `1` | **已在 D125 下线**：列留在老库里但不再读写（`SETTING_SPECS` 名单一撤，读写两侧都按名单取键，孤儿列自动忽略）；新建库由 spec 决定不再带这一列 |
| `skip_existing` | INTEGER | NOT NULL；默认 `1` | 跳过已下载作品（按 download_record 判定） |
| `thread_count` | INTEGER | NOT NULL；默认 `4` | 下载线程数 |
| `request_timeout` | INTEGER | NOT NULL；默认 `60` | 请求超时（秒） |
| `retry_count` | INTEGER | NOT NULL；默认 `3` | 失败重试次数 |
| `chunk_size_kb` | INTEGER | NOT NULL；默认 `64` | 分块大小（KB） |
| `min_file_size_kb` | INTEGER | NOT NULL；默认 `1` | 小于该大小的文件丢弃（KB） |
| `scroll_wait` | INTEGER | NOT NULL；默认 `5` | 滚动采集每屏等待（秒） |
| `headless` | INTEGER | NOT NULL；默认 `0` | 浏览器无头模式 |
| `save_dir` | TEXT | NOT NULL；默认 `'video'` | 全局保存目录 |
| `init_url` | TEXT | NOT NULL；默认 `''` | 接管浏览器时打开的初始链接 |
| `log_level` | TEXT | NOT NULL；默认 `'INFO'` | 日志级别 |
| `log_dir` | TEXT | NOT NULL；默认 `'video/Log'` | 日志目录 |
| `log_keep_days` | INTEGER | NOT NULL；默认 `0` | 日志保留天数，0 = 永久 |
| `updated_at` | TEXT | — | 最近修改时间 |

当前 **1** 行。
> 改库时不要重建这张表：新增列走 `_ensure_columns` 原地升级，保住既有设置。

样例（前 1 行）：

| id | user_avatar_download | video_cover_download | video_music_download | video_desc_download | image_music_download | image_desc_download | quick_download | frontpage_only | force_best_quality | prefer_h264 | skip_existing | thread_count | request_timeout | retry_count | chunk_size_kb | min_file_size_kb | scroll_wait | headless | save_dir | init_url | log_level | log_dir | log_keep_days | updated_at |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 1 | 4 | 60 | 3 | 64 | 1 | 5 | 0 | video | （空串） | INFO | video/Log | 0 | 2026-10-10 18:54:19 |

## meta

元信息键值对：schema 版本、建库时间、迁移来源等。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `key` | TEXT | 主键 | 键 |
| `value` | TEXT | — | 值（schema_version 当前为 4） |

当前 **4** 行。

样例（前 4 行）：

| key | value |
|---|---|
| schema_version | 4 |
| created_at | 2026-10-04 20:05:20 |
| account_nickname | 🍁 |
| account_avatar | https://p3-pc-sign.douyinpic.com/aweme-avatar/tos-cn-i-0813… |

## name_rule

文件名模板，单行表（id 恒为 1）。改动前必须过 `core/naming.check_template`：错误 = 拒绝保存，警告 = 允许但提示覆盖风险。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 恒为 1（CHECK 约束） |
| `datetime_format` | TEXT | NOT NULL；默认 `'%Y%m%d%H%M%S'` | 时间戳格式（strftime） |
| `desc_length` | INTEGER | NOT NULL；默认 `50` | 描述截断长度 |
| `video_name` | TEXT | NOT NULL；默认 `'%authorName_%desc_%id'` | 视频文件名模板 |
| `image_name` | TEXT | NOT NULL；默认 `'%basename'` | 图集内图片文件名模板 |
| `image_album_name` | TEXT | NOT NULL；默认 `'%authorName_%desc_%id'` | 图集目录名模板 |
| `avatar_name` | TEXT | NOT NULL；默认 `'%authorName'` | 头像文件名模板 |
| `updated_at` | TEXT | — | 最近修改时间 |

当前 **1** 行。

样例（前 1 行）：

| id | datetime_format | desc_length | video_name | image_name | image_album_name | avatar_name | updated_at |
|---|---|---|---|---|---|---|---|
| 1 | %Y%m%d%H%M%S | 50 | %authorName_%desc_%id | %basename | %authorName_%desc_%id | %authorName | 2026-10-04 20:05:20 |

## task_run

任务历史（每次任务一行）。「下载记录」页的任务历史读这里；计数是基线差值口径（pool.stats 是累计的，不能直接用）。

| 字段 | 类型 | 约束 | 说明 |
|---|---|---|---|
| `id` | INTEGER | 主键 | 自增主键 |
| `task_type` | TEXT | NOT NULL | 任务类型：home/like/my_like/favorite/collection/single/batch |
| `target_url` | TEXT | 默认 `''` | 任务目标链接 |
| `target_label` | TEXT | 默认 `''` | 目标显示名（作者昵称等） |
| `status` | TEXT | NOT NULL；默认 `'running'` | running/completed/cancelled/failed/partial |
| `total_count` | INTEGER | NOT NULL；默认 `0` | 采集到的作品总数 |
| `success_count` | INTEGER | NOT NULL；默认 `0` | 本次成功数 |
| `failed_count` | INTEGER | NOT NULL；默认 `0` | 本次失败数 |
| `skipped_count` | INTEGER | NOT NULL；默认 `0` | 本次跳过数（已存在等） |
| `total_bytes` | INTEGER | NOT NULL；默认 `0` | 本次下载总字节 |
| `started_at` | TEXT | — | 开始时间 |
| `finished_at` | TEXT | — | 结束时间 |
| `trigger` | TEXT | NOT NULL；默认 `'manual'` | 触发来源：manual（界面）/ ui（界面任务）/ 其他 |
| `resumed_from` | INTEGER | — |  |

索引：
- `CREATE INDEX idx_run_time ON task_run (started_at DESC)`

当前 **33** 行。

样例（前 5 行）：

| id | task_type | target_url | target_label | status | total_count | success_count | failed_count | skipped_count | total_bytes | started_at | finished_at | trigger | resumed_from |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 5 | home | https://www.douyin.com/user/MS4wLjABAAAAotdAzVoVah8_pZPK0RI… | 七鸢 | completed | 92 | 92 | 0 | 0 | 176925412 | 2026-10-07 01:30:21 | 2026-10-07 01:30:37 | manual | NULL |
| 6 | home | https://www.douyin.com/user/MS4wLjABAAAADF0NAmrDIrsjUt4T5Lw… | 月亮Yuna | completed | 28 | 28 | 0 | 0 | 61298096 | 2026-10-07 01:30:41 | 2026-10-07 01:30:51 | manual | NULL |
| 7 | home | https://www.douyin.com/user/MS4wLjABAAAAGNpyAmhfQr43z-YUdOI… | 金桔希希子 | completed | 411 | 411 | 0 | 0 | 198518468 | 2026-10-07 01:31:02 | 2026-10-07 01:31:21 | manual | NULL |
| 8 | home | https://www.douyin.com/user/MS4wLjABAAAAdEBnp92UYuqJKuElt6r… | 一只妍 | completed | 115 | 115 | 0 | 0 | 276496836 | 2026-10-07 01:31:25 | 2026-10-07 01:31:40 | manual | NULL |
| 9 | home | https://www.douyin.com/user/MS4wLjABAAAA1zKBmOX-YXDi-sRsvxt… | 吃草会莓 | completed | 24 | 24 | 0 | 0 | 53077417 | 2026-10-07 04:00:19 | 2026-10-07 04:00:29 | manual | NULL |
