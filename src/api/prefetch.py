"""后台预取：提前检测并缓存当前图之后的八张待审图。

设计：
  - 单后台线程 + 去重队列（按优先级）。当前图之后的第一张优先级最高
  - 只处理 pending_review 且 prepared_at IS NULL 的图
  - 预取只写检测结果/裁剪/候选，不改变审批状态
  - 队列去重；同一图由 prepare_image 的 per-image 锁保证只检测一次
"""

from __future__ import annotations

import queue
import threading
from pathlib import Path

from src.api.review import prepare_image
from src.db import connect, next_pending_review_ids

PREFETCH_COUNT = 8


class PrefetchWorker:
    def __init__(self):
        self._q: "queue.Queue[int]" = queue.Queue()
        self._pending: set[int] = set()
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="prefetch", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._q.put(0)  # 唤醒退出

    def enqueue(self, image_ids: list[int]) -> None:
        for iid in image_ids:
            if iid <= 0:
                continue
            with self._lock:
                if iid in self._pending:
                    continue
                self._pending.add(iid)
            self._q.put(iid)

    def enqueue_after(self, image_id: int | None) -> list[int]:
        """把 image_id 之后最多八张待审未检测图加入队列。返回加入的 id。"""
        if image_id is None:
            return []
        conn = connect()
        try:
            ids = next_pending_review_ids(conn, image_id, limit=PREFETCH_COUNT,
                                          unprepared_only=True)
        finally:
            conn.close()
        self.enqueue(ids)
        return ids

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                iid = self._q.get(timeout=1)
            except queue.Empty:
                continue
            if iid == 0:
                break
            try:
                # 只处理仍未检测的（可能已被其他请求处理）
                conn = connect()
                try:
                    row = conn.execute(
                        "SELECT prepared_at FROM image WHERE id=?", (iid,)).fetchone()
                finally:
                    conn.close()
                if row is not None and row["prepared_at"] is None:
                    prepare_image(iid)
            except Exception:
                pass
            finally:
                with self._lock:
                    self._pending.discard(iid)


_worker: PrefetchWorker | None = None


def get_worker() -> PrefetchWorker:
    global _worker
    if _worker is None:
        _worker = PrefetchWorker()
    return _worker
