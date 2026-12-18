# -*- coding: utf-8 -*-
"""下载记录、任务历史与清单关联 mixin。"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional

from .constants import (
    PRIMARY_MEDIA_TYPES,
    RECORD_MEDIA_TYPES,
    RECORD_STATUSES,
    RUN_STATUSES,
    _now,
)

# 「按主播筛选」下拉一次最多列多少位（T13）。
#
# 这是每次进记录页 / 媒体库都要拉的一次 GROUP BY，选项本身也是 DOM 节点。
# 200 位已经盖住真实用量的两个数量级；超出的部分由界面用 `record_author_total()`
# 算出差额报一句「还有 N 位未列出」，而不是把几百个 option 全铺出来。
RECORD_AUTHOR_LIMIT = 200


class RecordsMixin:
    """ConfigDB 的 download_record / task_run 读写能力。"""

    # ---------- 下载记录（download_record）----------
    #
    # 这张表是「按作品去重」的基石：以前判断"下过没有"靠 os.path.exists，
    # 一旦改了文件名模板或保存目录，同一个作品就会被重新下一遍。
    # 改成查记录后，去重与文件名、路径彻底解耦。
    #
    # media_type / status 的合法值放在 Python 侧校验，**不写进 CHECK 约束**：
    # 清单的 list_type 已经吃过一次亏（改 CHECK 要重建表），这里不再重复。

    # 写入语句只此一份：单条与批量共用，免得两处 SQL 各自漂移。
    _INSERT_RECORD_SQL = """
                INSERT INTO download_record
                    (aweme_id, author_sec_uid, author_name, title, media_type,
                     file_path, file_size, width, height, status, error_message,
                     task_run_id, downloaded_at, published_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT (aweme_id, file_path) DO UPDATE SET
                    title = excluded.title,
                    media_type = excluded.media_type,
                    file_size = excluded.file_size,
                    width = excluded.width,
                    height = excluded.height,
                    status = excluded.status,
                    error_message = excluded.error_message,
                    task_run_id = excluded.task_run_id,
                    downloaded_at = excluded.downloaded_at,
                    published_at = CASE WHEN excluded.published_at <> ''
                                        THEN excluded.published_at
                                        ELSE download_record.published_at END
                """

    @staticmethod
    def record_params(aweme_id: str, media_type: str = "video", file_path: str = "",
                      file_size: int = 0, title: str = "", author_sec_uid: str = "",
                      author_name: str = "", width: int = 0, height: int = 0,
                      status: str = "success", error_message: str = "",
                      task_run_id: Optional[int] = None,
                      published_at: str = "") -> Optional[tuple]:
        """校验一条下载记录并摊平成 SQL 参数元组；aweme_id 为空时返回 None。

        aweme_id 为空没有作品 ID，无法用于去重，直接丢弃（沿用旧行为）。
        media_type / status 不在白名单里**直接报错**，不再静默改写成
        video / success：那样写出来的错数据看着一切正常，查起来只能靠猜
        （调用方是 download_service，它把异常记成一条 warn，不影响下载结果本身）。
        """
        aweme_id = str(aweme_id or "").strip()
        if not aweme_id:
            return None
        media_type = str(media_type or "").strip()
        if media_type not in RECORD_MEDIA_TYPES:
            raise ValueError(
                f"未知的媒体类型：{media_type!r}（合法值：{'/'.join(RECORD_MEDIA_TYPES)}）"
            )
        status = str(status or "").strip()
        if status not in RECORD_STATUSES:
            raise ValueError(
                f"未知的记录状态：{status!r}（合法值：{'/'.join(RECORD_STATUSES)}）"
            )
        return (
            aweme_id, author_sec_uid, author_name, title, media_type, file_path,
            int(file_size or 0), int(width or 0), int(height or 0),
            status, error_message, task_run_id, _now(), published_at or "",
        )

    def add_download_record(
        self,
        aweme_id: str,
        media_type: str = "video",
        file_path: str = "",
        file_size: int = 0,
        title: str = "",
        author_sec_uid: str = "",
        author_name: str = "",
        width: int = 0,
        height: int = 0,
        status: str = "success",
        error_message: str = "",
        task_run_id: Optional[int] = None,
        published_at: str = "",
    ) -> Optional[int]:
        """写一条下载记录；同一 (作品, 文件) 重复写会覆盖。

        返回记录 id；aweme_id 为空时返回 None（没有作品 ID 的记录无法用于去重）。
        """
        params = self.record_params(
            aweme_id, media_type, file_path, file_size, title, author_sec_uid,
            author_name, width, height, status, error_message, task_run_id,
            published_at,
        )
        if params is None:
            return None
        with self.tx() as conn:
            cursor = conn.execute(self._INSERT_RECORD_SQL, params)
            return cursor.lastrowid

    def add_download_records(self, records: Iterable[Dict[str, Any]]) -> int:
        """一次事务写多条下载记录，返回写入条数。

        为什么需要它：采集一批几十个文件时，逐条调 `add_download_record`
        就是逐条 COMMIT —— WAL 模式下每一次都要落盘。调用方
        （download_service._collect_downloaded）手上本来就有整批结果，
        合成一个事务写，往返次数从 N 降到 1。

        每行独立校验：`record_params` 抛错的行会**中断整批**（与单条版一致，
        因为白名单违规意味着调用方有 bug，不该被静默跳过）。
        """
        params = [self.record_params(**row) for row in records]
        params = [item for item in params if item is not None]
        if not params:
            return 0
        with self.tx() as conn:
            conn.executemany(self._INSERT_RECORD_SQL, params)
        return len(params)

    def fill_missing_published_at(self, pairs: Iterable[tuple]) -> int:
        """按作品 ID 补上还没有发布时间的记录，返回补了多少条。

        给「跳过已下载作品」那一步用：老记录是在没有这一列的年代写下的，
        只有重新采集时才再从 aweme 上认一次发布时间。
        数量用 UPDATE 前先数一次得来 —— `executemany` 的 rowcount 口径不可靠，
        而这条数字要进日志，不能虚报。
        """
        rows = [(str(ts or ""), str(aweme_id or "").strip())
                for aweme_id, ts in pairs
                if str(aweme_id or "").strip() and ts]
        if not rows:
            return 0
        missing = "(published_at = '' OR published_at IS NULL)"
        ids = list(dict.fromkeys(aweme_id for _, aweme_id in rows))
        with self.tx() as conn:
            filled = 0
            for start in range(0, len(ids), 500):     # 避开 SQLite 变量个数上限
                chunk = ids[start:start + 500]
                filled += int(conn.execute(
                    f"SELECT COUNT(*) FROM download_record WHERE {missing} "
                    f"AND aweme_id IN ({','.join('?' * len(chunk))})",
                    chunk,
                ).fetchone()[0])
            conn.executemany(
                f"UPDATE download_record SET published_at = ? "
                f"WHERE aweme_id = ? AND {missing}",
                rows,
            )
            return filled

    def downloaded_aweme_ids(self, aweme_ids: Iterable[str]) -> set:
        """这批作品里哪些**成功下载过**。供去重使用（一次查完，别在循环里查）。

        只认主媒体（video / image_album）：图集里的第 2 张、封面、背景音乐也是
        success 记录，但"只下到封面或音乐"不算这个作品下过（决策记录 D10）。
        不加这一道，一个图集下成了首图以外的一张就会让整条作品被跳过。
        """
        ids = [str(i).strip() for i in aweme_ids if str(i or "").strip()]
        if not ids:
            return set()
        found: set = set()
        kinds = ",".join("?" * len(PRIMARY_MEDIA_TYPES))
        # 分批查，避开 SQLite 的变量个数上限（默认 999）
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"SELECT DISTINCT aweme_id FROM download_record "
                f"WHERE status = 'success' AND media_type IN ({kinds}) "
                f"AND aweme_id IN ({placeholders})",
                (*PRIMARY_MEDIA_TYPES, *chunk),
            ).fetchall()
            found.update(r["aweme_id"] for r in rows)
        return found

    def downloaded_video_heights(self, aweme_ids: Iterable[str]) -> dict:
        """这批视频作品此前成功下到的**最高分辨率高度**，供画质升级判断。

        与 `downloaded_aweme_ids` 分工：那张只答"下没下过"，这张答"下到的多高"。
        只认 `media_type='video'` 的 success 记录——图集只记首图高度，拿它比分辨率
        会误判，所以图集不进这张表、也不参与升级（见决策记录，Option A）。
        """
        ids = [str(i).strip() for i in aweme_ids if str(i or "").strip()]
        if not ids:
            return {}
        best: dict = {}
        # 分批查，避开 SQLite 的变量个数上限（默认 999）
        for start in range(0, len(ids), 500):
            chunk = ids[start:start + 500]
            placeholders = ",".join("?" * len(chunk))
            rows = self.conn.execute(
                f"SELECT aweme_id, MAX(height) AS h FROM download_record "
                f"WHERE status = 'success' AND media_type = 'video' "
                f"AND aweme_id IN ({placeholders}) GROUP BY aweme_id",
                chunk,
            ).fetchall()
            for r in rows:
                best[r["aweme_id"]] = int(r["h"] or 0)
        return best

    # 排序的字段与方向各走一份白名单，能进 SQL 的只有这里列出的值 ——
    # 界面传来的键绝不参与拼接，脏值一律回落默认档（tests/test_record.py [8]
    # 有一条就是拿 "id; DROP TABLE download_record" 试的）。
    # published 给作品记录页（还没补上发布时间的老记录自然沉底）；
    # downloaded 给主页「最近下载」——那一栏说的就是刚下下来的东西。
    RECORD_SORT_FIELDS: Dict[str, str] = {
        "published": "published_at",
        "downloaded": "downloaded_at",
    }
    RECORD_SORT_DIRS: Dict[str, str] = {"asc": "ASC", "desc": "DESC"}

    @classmethod
    def _record_order_by(cls, order: str = "downloaded",
                         direction: str = "desc") -> str:
        """拼 ORDER BY 片段。id 跟着同方向兜底，同一秒的两条才有稳定次序。"""
        field = cls.RECORD_SORT_FIELDS.get(order or "") or cls.RECORD_SORT_FIELDS["downloaded"]
        way = cls.RECORD_SORT_DIRS.get((direction or "").lower()) or "DESC"
        return f"{field} {way}, id {way}"

    @staticmethod
    def _record_filters(task_run_id: Optional[int] = None,
                        author_uid: str = "",
                        author_name: str = "",
                        media_types: Iterable[str] = ()) -> tuple:
        """拼 WHERE 片段与绑定参数：这里只出列名，值全走 ? 绑定。

        主播维度以 sec_uid 为准（昵称改过也算同一个人）。但早期建档失败那批
        老数据的 author_sec_uid 是空串，只能退化成按昵称认 —— 两条路必须**分开**
        写：uid 为空时若还写成 `author_sec_uid = '' OR …`，这一项会把库里所有
        老数据一锅端，而不是只挑出这位主播的。

        media_types 是**一组**类型而不是单个：媒体库页头分的是「视频 / 图片 /
        音频 / 其他」四档，其中「图片」同时盖 `image_album` 与 `image`（图集的
        代表行与图集内的第 2 张起，界面上都是图片）。白名单外的值在这里再滤一遍
        —— 调用方（接口层）已经滤过，但这里是最后一道，SQL 只认白名单里的字面量。
        """
        clauses: List[str] = []
        args: List[Any] = []
        if task_run_id:
            clauses.append("task_run_id = ?")
            args.append(int(task_run_id))
        if author_uid:
            clauses.append("author_sec_uid = ?")
            args.append(author_uid)
        elif author_name:
            clauses.append("(author_sec_uid = '' AND author_name = ?)")
            args.append(author_name)
        kinds = [k for k in (media_types or ()) if k in RECORD_MEDIA_TYPES]
        if kinds:
            clauses.append(f"media_type IN ({','.join('?' * len(kinds))})")
            args.extend(kinds)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        return where, tuple(args)

    def get_download_records(self, limit: int = 200,
                             aweme_id: str = "",
                             task_run_id: Optional[int] = None,
                             offset: int = 0,
                             order: str = "downloaded",
                             direction: str = "desc",
                             author_uid: str = "",
                             author_name: str = "",
                             media_types: Iterable[str] = ()) -> List[Dict[str, Any]]:
        """下载记录。task_run_id 是给界面「从任务历史跳到该次明细」用的，
        author_uid / author_name 是作品记录页「按主播筛选」用的，
        media_types 是媒体库页「按类型筛」用的 —— 三者可以同时生效
        （跳进某次任务后再按主播、再按类型收窄）。

        offset 是界面分页翻页用的：只取当页那几行，别把几百上千条一次拉进内存。
        """
        tail = " LIMIT ? OFFSET ?" if offset else " LIMIT ?"
        # 按作品 ID 查是内部去重/回查的口径，只认「刚下下来的」序，不跟界面档位走。
        if aweme_id:
            args: tuple = (aweme_id, limit, offset) if offset else (aweme_id, limit)
            rows = self.conn.execute(
                "SELECT * FROM download_record WHERE aweme_id = ? "
                "ORDER BY downloaded_at DESC" + tail, args
            ).fetchall()
            return [dict(r) for r in rows]

        where, bound = self._record_filters(task_run_id, author_uid, author_name, media_types)
        order_by = self._record_order_by(order, direction)
        args = bound + ((limit, offset) if offset else (limit,))
        rows = self.conn.execute(
            f"SELECT * FROM download_record{where} ORDER BY {order_by}" + tail, args
        ).fetchall()
        return [dict(r) for r in rows]

    def download_record_count(self, task_run_id: Optional[int] = None,
                              author_uid: str = "", author_name: str = "",
                              media_types: Iterable[str] = ()) -> int:
        """记录总数。过滤条件必须和 get_download_records 是同一套，
        否则界面按它算出来的页数跟实际能翻到的行数对不上。"""
        where, args = self._record_filters(task_run_id, author_uid, author_name, media_types)
        return self.conn.execute(
            f"SELECT COUNT(*) FROM download_record{where}", args
        ).fetchone()[0]

    def record_type_counts(self) -> Dict[str, int]:
        """每种媒体类型各有多少条（媒体库页头那句「视频 336 · 图片 71 · 音频 2」）。

        走 GROUP BY 而不筛任何条件：那行总览说的是"库里有什么"，不跟着当前
        选中的类型档走 —— 跟着筛就永远只显示选中那一档的数字，读起来像总数变了。
        认不出的类型照样成键（历史上可能写进过别的值），由调用方决定要不要显示。
        """
        rows = self.conn.execute(
            "SELECT media_type, COUNT(*) AS n FROM download_record GROUP BY media_type"
        ).fetchall()
        return {str(r["media_type"] or ""): int(r["n"]) for r in rows}

    def list_record_authors(self, limit: int = RECORD_AUTHOR_LIMIT) -> List[Dict[str, Any]]:
        """作品记录里出现过的主播，给界面「按主播筛选」下拉当选项。

        按 (sec_uid, 昵称) 一起归并，**不**只按 sec_uid：同一个人改过名会分成两行，
        这是故意的 —— 筛选项得跟表里显示的那个名字对得上，否则选了「新昵称」
        却筛出一批显示旧昵称的行，看着像筛错了。sec_uid 为空的老数据各自按昵称成组，
        与 _record_filters 的两条分支一一对应，所以下拉里的条数就是筛出来的行数。

        条数多的排前面，同条数按昵称排，免得每次打开顺序都在跳。
        没有昵称的记录（单条作品下载没带作者信息）不进选项：空白项没法选。

        **有条数上限**（T13）：这是每次进页面都要拉的一次 GROUP BY，全量铺进下拉
        在几百位之后就是白白拖着走。`limit <= 0` 表示不限（内部调用与测试用）；
        界面拿 `record_author_total()` 比一下就知道有没有被截断。
        """
        sql = (
            "SELECT author_sec_uid, author_name, COUNT(*) AS n FROM download_record "
            "WHERE author_name <> '' "
            "GROUP BY author_sec_uid, author_name "
            "ORDER BY n DESC, author_name COLLATE NOCASE"
        )
        args: tuple = ()
        if limit and limit > 0:
            sql += " LIMIT ?"
            args = (int(limit),)
        rows = self.conn.execute(sql, args).fetchall()
        return [{"sec_uid": r["author_sec_uid"] or "",
                 "name": r["author_name"] or "",
                 "count": int(r["n"])} for r in rows]

    def record_author_total(self) -> int:
        """下拉该有多少项（不受 limit 影响），给界面判断"还有 N 位没列出来"。

        口径必须与 `list_record_authors()` 的 GROUP BY 完全一致，否则截断提示
        会算出一个不存在的差额。
        """
        return int(self.conn.execute(
            "SELECT COUNT(*) FROM ("
            "  SELECT 1 FROM download_record WHERE author_name <> '' "
            "  GROUP BY author_sec_uid, author_name"
            ")"
        ).fetchone()[0])

    def record_author_summary(self, limit: int = RECORD_AUTHOR_LIMIT) -> tuple:
        """一次扫表同时给出「按主播筛选」的选项与总项数（T13 的截断判断）。

        原先接口层要依次跑 `list_record_authors()` 与 `record_author_total()`，
        同一张表扫两遍、GROUP BY 做两次；窗口函数把总组数挂在每一行上，
        LIMIT 只截断返回的行数，不影响 `SUM(COUNT(*)) OVER ()` 算出的全量总数。
        口径与两个旧方法一致（空昵称不列、按 (sec_uid, 昵称) 归并、条数降序）。
        """
        sql = (
            "SELECT author_sec_uid, author_name, COUNT(*) AS n, "
            "COUNT(*) OVER () AS total FROM download_record "
            "WHERE author_name <> '' "
            "GROUP BY author_sec_uid, author_name "
            "ORDER BY n DESC, author_name COLLATE NOCASE"
        )
        args: tuple = ()
        if limit and limit > 0:
            sql += " LIMIT ?"
            args = (int(limit),)
        rows = self.conn.execute(sql, args).fetchall()
        total = int(rows[0]["total"]) if rows else 0
        return (
            [{"sec_uid": r["author_sec_uid"] or "",
              "name": r["author_name"] or "",
              "count": int(r["n"])} for r in rows],
            total,
        )

    def delete_download_record(self, record_id: int) -> bool:
        """删一条下载记录。只删记录，磁盘文件一律不动（界面提示也是这么写的）。"""
        with self.tx() as conn:
            cursor = conn.execute(
                "DELETE FROM download_record WHERE id = ?", (int(record_id),)
            )
            return bool(cursor.rowcount)

    def clear_download_records(self) -> int:
        """清空下载记录（用于"强制重新下载一遍"）。"""
        with self.tx() as conn:
            cursor = conn.execute("DELETE FROM download_record")
            return cursor.rowcount or 0

    # ---------- 任务历史（task_run）----------

    def start_task_run(self, task_type: str, target_url: str = "",
                       target_label: str = "", trigger: str = "manual",
                       resumed_from: Optional[int] = None) -> int:
        """开一条任务历史。`resumed_from` 非空表示这是续跑（续自哪条 run）。

        断点续传的落点：`resume_task()` 校验通过后走与 `/api/tasks` 相同的
        提交路径，由 `_begin_task_run` 把入口注入的 `resume_of` 在这里写进
        新行（见 docs/data-layer.md §3.3）。不传即 NULL（原生任务）。
        """
        with self.tx() as conn:
            cursor = conn.execute(
                "INSERT INTO task_run (task_type, target_url, target_label, status, "
                "started_at, trigger, resumed_from) "
                "VALUES (?, ?, ?, 'running', ?, ?, ?)",
                (task_type, target_url, target_label, _now(), trigger,
                 int(resumed_from) if resumed_from else None),
            )
            return int(cursor.lastrowid)

    def finish_task_run(self, run_id: Optional[int], status: str = "completed",
                        total_count: int = 0, success_count: int = 0,
                        failed_count: int = 0, skipped_count: int = 0,
                        total_bytes: int = 0) -> None:
        if not run_id:
            return
        status = status if status in RUN_STATUSES else "completed"
        with self.tx() as conn:
            conn.execute(
                "UPDATE task_run SET status = ?, total_count = ?, success_count = ?, "
                "failed_count = ?, skipped_count = ?, total_bytes = ?, finished_at = ? "
                "WHERE id = ?",
                (status, int(total_count), int(success_count), int(failed_count),
                 int(skipped_count), int(total_bytes), _now(), int(run_id)),
            )

    def get_task_run(self, run_id: int) -> Optional[Dict[str, Any]]:
        """读一条任务历史（resume 校验用）；不存在返回 None。"""
        row = self.conn.execute(
            "SELECT * FROM task_run WHERE id = ?", (int(run_id),)
        ).fetchone()
        return dict(row) if row else None

    def finish_orphan_task_runs(self) -> List[int]:
        """把停留 `running` 的 task_run 结算成 `cancelled`，返回结算的 id。

        内核被杀 / 崩溃留下的行没人收尾：不开工结算，记录页会永远显示
        "还在跑"（G4）。结算成 cancelled 而不是 failed —— 内核死了任务就是
        停了，与用户主动停止同权，可以「继续」（C9）。

        幂等：第二次调用没有 running 行可结算，返回空列表。已收尾的行
        （completed / cancelled / failed）`finished_at` 不被改写。
        """
        with self.tx() as conn:
            rows = conn.execute(
                "SELECT id FROM task_run WHERE status = 'running' ORDER BY id"
            ).fetchall()
            ids = [int(r["id"]) for r in rows]
            if not ids:
                return []
            conn.execute(
                "UPDATE task_run SET status = 'cancelled', finished_at = ? "
                "WHERE status = 'running'",
                (_now(),),
            )
            return ids

    def get_task_runs(self, limit: int = 50, offset: int = 0) -> List[Dict[str, Any]]:
        if offset:
            rows = self.conn.execute(
                "SELECT * FROM task_run ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM task_run ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return [dict(r) for r in rows]

    def task_run_count(self) -> int:
        return self.conn.execute("SELECT COUNT(*) FROM task_run").fetchone()[0]

    def delete_task_run(self, run_id: int) -> bool:
        """删一条任务历史。download_record 的 task_run_id 与子的 resumed_from
        会置空，作品记录本身保留。

        子的 resumed_from 置空与 task_run_id 置空同一口径（docs/data-layer.md
        §3.6）：父行没了，"续自谁"这个指向就悬空了，而本列刻意不设外键
        （ALTER ADD COLUMN 带 REFERENCES 受 SQLite 限制），只能走代码。
        """
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_record SET task_run_id = NULL WHERE task_run_id = ?",
                (int(run_id),)
            )
            conn.execute(
                "UPDATE task_run SET resumed_from = NULL WHERE resumed_from = ?",
                (int(run_id),)
            )
            cursor = conn.execute("DELETE FROM task_run WHERE id = ?", (int(run_id),))
            return bool(cursor.rowcount)

    def clear_task_runs(self) -> int:
        """清空任务历史（只清 task_run，作品记录不动）。"""
        with self.tx() as conn:
            conn.execute("UPDATE download_record SET task_run_id = NULL")
            cursor = conn.execute("DELETE FROM task_run")
            return cursor.rowcount or 0

    def link_list_author(self, item_id: int, author_id: Optional[int]) -> None:
        """把下载清单条目挂到主页档案上（档案删除时自动置空）。"""
        with self.tx() as conn:
            conn.execute(
                "UPDATE download_list SET author_id = ? WHERE id = ?", (author_id, item_id)
            )
