# -*- coding: utf-8 -*-
"""
多线程下载池。

原先每个作品串行 requests.get 下载，几十条作品要等很久。这里把「下载」
从业务流程里剥出来：服务层只负责产出 DownloadJob，并发、重试、进度上报、
统计、取消都由本模块负责。

并发槽位（slot）是固定的 0..workers-1，观察者据此把进度显示在同一行上，
避免并发时进度条数量无限增长。
"""

from __future__ import annotations

import queue
import threading
from concurrent.futures import Future, ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

from .cancel import CancelledError, CancellationToken
from .domain import DownloadJob, DownloadResult, TaskStats
from .ports import (
    CancellationTokenPort,
    DownloadObserver,
    FetcherPort,
    NullObserver,
    TaskContext,
)


# 并发上限：数据库层也会限制，这里再兜一次底（防止外部直接传入异常值）
MAX_WORKERS = 32


@dataclass
class PoolConfig:
    """下载池参数，全部来自数据库设置。"""

    workers: int = 4
    timeout: int = 60
    retries: int = 3
    chunk_size: int = 64 * 1024
    min_file_size: int = 1024
    skip_existing: bool = True

    @classmethod
    def from_settings(cls, settings: Mapping[str, Any]) -> "PoolConfig":
        def get(key: str, default: Any) -> Any:
            return settings.get(key, default)

        return cls(
            workers=min(MAX_WORKERS, max(1, int(get("thread_count", 4) or 4))),
            timeout=max(5, int(get("request_timeout", 60) or 60)),
            retries=max(0, int(get("retry_count", 3) or 0)),
            chunk_size=max(1024, int(get("chunk_size_kb", 64) or 64) * 1024),
            min_file_size=max(0, int(get("min_file_size_kb", 1) or 0) * 1024),
            skip_existing=bool(int(get("skip_existing", 1) or 0)),
        )


class DownloadPool:
    """固定并发的下载池。"""

    def __init__(
        self,
        fetcher: FetcherPort,
        context: Optional[TaskContext] = None,
        config: Optional[PoolConfig] = None,
        observer: Optional[DownloadObserver] = None,
        token: Optional[CancellationTokenPort] = None,
    ) -> None:
        self.fetcher = fetcher
        self.ctx = context
        self.config = config or PoolConfig()
        self.observer = observer or NullObserver()
        self.token = token or CancellationToken()

        self.stats = TaskStats()
        # 在途推送用的基线：stats 是跨任务累计的（换池还会 merge 过来），直接推
        # 累计值会让界面的「本次统计」在收尾之前一直显示全局总数。
        self._stats_base: Dict[str, int] = {}
        self._slots: "queue.Queue[int]" = queue.Queue()
        for i in range(self.config.workers):
            self._slots.put(i)
        self._executor = ThreadPoolExecutor(
            max_workers=self.config.workers, thread_name_prefix="dl"
        )
        self._lock = threading.Lock()
        self._pending: List[Future] = []
        # Future → DownloadJob 映射。as_completed() 只回传 Future，不带原始
        # 任务；异常归属和 wait() 都需要靠它把结果对回正确的 job。
        self._job_of: Dict[Future, DownloadJob] = {}
        self._closed = False

    def _job_for(self, future: Future) -> DownloadJob:
        """取回 Future 对应的任务；映射缺失时退回空任务，保证类型契约成立。"""
        return self._job_of.get(future) or DownloadJob(url="", dest="")

    @property
    def busy(self) -> bool:
        """还有在途任务吗。

        重建下载池前必须问这一句：旧池被 `shutdown(wait=False)` 扔掉之后，
        在途线程仍会调 `_record()`，但记的是**被丢弃的那份 stats**——
        而任务历史是用 `pool.stats` 跟基线做差算的（见
        download_service.task._run_stats_delta），这一截就凭空少了。
        """
        with self._lock:
            return any(not future.done() for future in self._pending)

    # ---------- 在途统计的口径 ----------

    def mark_baseline(self) -> None:
        """记一笔「本次任务从这里开始算」。"""
        self._stats_base = self.stats.as_dict()

    @property
    def session_stats(self) -> Dict[str, int]:
        """自上次 `mark_baseline()` 以来的量 —— 推给界面的那一路用它。

        `stats` 是跨任务累计的（同一个池子跑完 A 再跑 B，计数一路加下去，
        换池时还会把旧值 merge 进来），而界面那一栏写的是「本次统计」：
        直接推累计值，批次收尾前显示的就是这台机器一共下过多少。
        任务历史那边另有同一时刻拍的基线（download_service.task._begin_task_run）。
        """
        base = self._stats_base
        return {key: max(0, value - int(base.get(key, 0) or 0))
                for key, value in self.stats.as_dict().items()}

    def carry_baseline_from(self, other: "DownloadPool") -> None:
        """换池时把基线一起搬过来。

        新池的累计值是从旧池 merge 来的，基线却不跟着走的话，在批与批之间换池
        （池子空着时改线程数就会换）会让在途数字当场跳回全局累计值。
        """
        self._stats_base = dict(other._stats_base)

    # ---------- 提交与执行 ----------

    def submit(self, job: DownloadJob) -> Future:
        """异步提交一个任务，返回 Future。可用 wait() 等待。"""
        if self._closed:
            raise RuntimeError("下载池已关闭")
        future = self._executor.submit(self._run_one, job)
        with self._lock:
            self._pending.append(future)
            self._job_of[future] = job
        return future

    def submit_many(self, jobs: Iterable[DownloadJob]) -> List[Future]:
        return [self.submit(job) for job in jobs]

    def _result_for(self, future: Future) -> DownloadResult:
        """把 Future 翻成结果；被取消（未执行）的 Future 合成一条 cancelled 结果。"""
        if future.cancelled():
            result = DownloadResult(job=self._job_for(future), ok=False,
                                    error="已取消", cancelled=True)
            self._record(result)
            return result
        try:
            return future.result()
        except Exception as exc:  # noqa: BLE001 - 单个任务异常不影响整批
            return DownloadResult(job=self._job_for(future), ok=False,
                                  error=str(exc))

    def run(self, jobs: Sequence[DownloadJob], message: str = "") -> List[DownloadResult]:
        """提交一批任务并阻塞等待全部完成。取消时取消未执行的 Future 并收齐结果。"""
        jobs = [j for j in jobs if j and j.url]
        if not jobs:
            return []
        total = len(jobs)
        results: List[DownloadResult] = []
        futures = self.submit_many(jobs)
        seen: set = set()
        for index, future in enumerate(as_completed(futures), start=1):
            seen.add(future)
            results.append(self._result_for(future))
            if self.ctx:
                self.ctx.step(index, total, message)
            if self.token.is_cancelled():
                for item in futures:
                    if not item.done():
                        item.cancel()
                break
        # 取消后未执行的 Future 已取消；仍在跑的 Future 等它们返回，结果集保持完整。
        for future in futures:
            if future not in seen:
                seen.add(future)
                results.append(self._result_for(future))
        with self._lock:
            self._drop_done_locked()
        return results

    def wait(self) -> List[DownloadResult]:
        """等待此前提交的所有任务完成；取消时同样收齐所有 Future 的结果。"""
        with self._lock:
            futures = list(self._pending)
        if self.token.is_cancelled():
            for future in futures:
                if not future.done():
                    future.cancel()
        results = [self._result_for(future) for future in futures]
        with self._lock:
            self._drop_done_locked()
        return results

    def _drop_done_locked(self) -> None:
        """清理已完成的 Future 与映射。调用方必须已持有 self._lock。"""
        self._pending = [f for f in self._pending if not f.done()]
        for future in list(self._job_of):
            if future.done():
                del self._job_of[future]

    def _run_one(self, job: DownloadJob) -> DownloadResult:
        """工作线程入口：取槽位 → 下载 → 归还槽位 → 记统计。"""
        if self.token.is_cancelled():
            result = DownloadResult(job=job, ok=False, error="已取消", cancelled=True)
            self._record(result)
            return result

        slot = self._slots.get()
        try:
            result = self.fetcher.download(job, self.observer, slot, self.token)
        except CancelledError as exc:
            result = DownloadResult(job=job, ok=False, error=str(exc), cancelled=True)
        except Exception as exc:
            result = DownloadResult(job=job, ok=False, error=str(exc))
        finally:
            self._slots.put(slot)

        self._record(result)
        return result

    def _record(self, result: DownloadResult) -> None:
        with self._lock:
            if result.cancelled:
                # 「用户点了停止」不是一次下载：不计进 failed（否则点一次停止就刷
                # 一串红色"下载失败"、失败计数还写进任务历史），也**不计进 total**
                # —— 计进去会破坏 `total = success + failed + skipped` 这个口径，
                # 而库里 task_run 存的正是这几个数。任务状态由 token 判成 cancelled。
                self.stats.cancelled += 1
            elif result.skipped:
                self.stats.total += 1
                self.stats.skipped += 1
            elif result.ok:
                self.stats.total += 1
                self.stats.success += 1
                self.stats.bytes += result.size
            else:
                self.stats.total += 1
                self.stats.failed += 1
        if self.ctx:
            if result.skipped:
                self.ctx.log(f"{result.job.title} 已存在，跳过", "info")
            elif result.cancelled:
                self.ctx.log(f"{result.job.title} 已取消", "warn")
            elif result.ok:
                self.ctx.log(f"{result.job.title} 下载完成", "success")
            else:
                self.ctx.log(f"{result.job.title} 下载失败：{result.error}", "error")
            self.ctx.stats(**self.session_stats)

    # ---------- 生命周期 ----------

    def shutdown(self, wait: bool = True) -> None:
        if self._closed:
            return
        self._closed = True
        self._executor.shutdown(wait=wait)

    def __enter__(self) -> "DownloadPool":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.shutdown(wait=True)


@dataclass
class BatchOutcome:
    """一批下载的结果汇总，供服务层判断是否继续滚动。"""

    results: List[DownloadResult] = field(default_factory=list)
    # 因命中下载记录而整批跳过的作品数（作品粒度，不对应具体的文件结果）。
    # 快速下载要靠它判断「最近的都下过了」，否则全部命中记录时不会停。
    record_skipped: int = 0

    @property
    def any_skipped(self) -> bool:
        return bool(self.record_skipped) or any(r.skipped for r in self.results)

    @property
    def failed(self) -> List[DownloadResult]:
        return [r for r in self.results if not r.ok and not r.skipped]

    @property
    def ok_count(self) -> int:
        return sum(1 for r in self.results if r.ok)
