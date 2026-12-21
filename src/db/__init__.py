"""SQLite 数据库：表结构、连接、通用查询。

设计要点：
  - 只存本地数据。角色等上游信息由 scripts/sync_upstream.py 从 1999 接口同步到
    role 表，运行时只读 SQLite，不依赖 1999 服务在线。
  - image 表用 origin 字段区分「照搬的已有数据」与「审批新增」，
    并提供 v_seed_images / v_new_images 两个视图，兼顾归类清晰与查询简单。
  - head_crop 是训练数据的核心表，每个确认的头一条记录。

审批状态（v2）：
  图片级：
    prepared_at  头部检测完成时间（检出 0 个头也写）
    deferred     待定
    flagged      标记
    approved     派生：已检测且无未完成头（检出 0 个头也视为已审批）
    pending_review 派生：未审批且未待定且非失败
  头部级：
    review_status: pending（待审）/ accepted（已确认）/ deleted（软删除）
  「删除框选」是软删除，行与裁图保留；重置会把整张图所有头（含已删除）恢复 pending。
"""

from __future__ import annotations

import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
# 数据目录默认 data/，可用 R1999_DATA_DIR 指向打包好的数据目录（镜像/发布包）
_DATA_DIR = Path(os.environ.get("R1999_DATA_DIR") or (PROJECT_ROOT / "data"))
# 可用环境变量指向测试用数据库副本；默认仍是数据目录下的 recognition.db
DB_PATH = Path(os.environ.get("R1999_DB") or (_DATA_DIR / "recognition.db"))

# 占位角色「未命名」：表示该图无角色（纯背景），迁移时必须排除
PLACEHOLDER_ROLE_IDS = {202, 0}
PLACEHOLDER_ROLE_NAMES = {"未命名", "id0"}

# 头部状态归一化：只有 pending / accepted / deleted 三种语义
VALID_HEAD_STATUS = ("pending", "accepted", "deleted")

from .schema_comments import DDL_STATEMENTS, iter_comment_rows

# 用 DELETE 日志模式而不是 WAL：本机 WAL 模式下每次连接 close 都会阻塞约 3 秒
# （WAL checkpoint/shm 释放缓慢），导致每个接口和图片请求都被拖慢。
# 本地单用户工具并发写入很少，DELETE 模式的短暂锁等待由 connect(timeout=30) 兜底。
# 建表 DDL（带 /* 注释 */）统一维护在 schema_comments.py，SQLite 会把它原样存进
# sqlite_master.sql；表/字段说明另同步到 schema_comment 表供 Navicat 直接查看。
_INDEX_VIEWS_SQL = """
CREATE UNIQUE INDEX IF NOT EXISTS idx_image_hash ON image(file_hash)
    WHERE file_hash IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_image_origin ON image(origin);
CREATE INDEX IF NOT EXISTS idx_image_category ON image(category);
CREATE INDEX IF NOT EXISTS idx_image_prepared ON image(prepared_at);

CREATE INDEX IF NOT EXISTS idx_ir_role ON image_role(role_id);

CREATE INDEX IF NOT EXISTS idx_hc_status ON head_crop(review_status);
CREATE INDEX IF NOT EXISTS idx_hc_role ON head_crop(assigned_role_id);
CREATE INDEX IF NOT EXISTS idx_hc_image ON head_crop(image_id);

CREATE INDEX IF NOT EXISTS idx_audit_action ON audit_log(action);

CREATE VIEW IF NOT EXISTS v_seed_images AS
    SELECT * FROM image WHERE origin = 'seed';
CREATE VIEW IF NOT EXISTS v_new_images AS
    SELECT * FROM image WHERE origin = 'new';
"""

SCHEMA = (
    "PRAGMA journal_mode = DELETE;\n"
    "PRAGMA foreign_keys = ON;\n\n"
    + ";\n\n".join(DDL_STATEMENTS) + ";\n"
    + _INDEX_VIEWS_SQL
)

# 派生状态 SQL（别名必须为 i）。注意 n_heads < 0 表示解码/检测失败。
APPROVED_SQL = """(
    i.prepared_at IS NOT NULL AND i.n_heads >= 0
    AND NOT EXISTS (
        SELECT 1 FROM head_crop h
        WHERE h.image_id = i.id AND h.review_status NOT IN ('accepted','deleted')
    )
)"""

PENDING_REVIEW_SQL = """(
    i.deferred = 0 AND i.n_heads >= 0 AND (
        i.prepared_at IS NULL OR EXISTS (
            SELECT 1 FROM head_crop h
            WHERE h.image_id = i.id AND h.review_status NOT IN ('accepted','deleted')
        )
    )
)"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: Path | None = None) -> sqlite3.Connection:
    p = Path(db_path) if db_path else DB_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: Path | None = None) -> sqlite3.Connection:
    conn = connect(db_path)
    conn.executescript(SCHEMA)
    # 轻量迁移：已有库补 head_crop.non_training 列
    cols = {r[1] for r in conn.execute("PRAGMA table_info(head_crop)").fetchall()}
    if "non_training" not in cols:
        conn.execute(
            "ALTER TABLE head_crop ADD COLUMN non_training INTEGER NOT NULL DEFAULT 0")
    sync_schema_comments(conn)
    conn.commit()
    return conn


def sync_schema_comments(conn: sqlite3.Connection) -> None:
    """把 schema_comments.py 里的表/字段说明写入 schema_comment 表（全量重建）。"""
    conn.execute("DELETE FROM schema_comment")
    conn.executemany(
        "INSERT INTO schema_comment(object_type, object_name, column_name, comment)"
        " VALUES (?,?,?,?)",
        list(iter_comment_rows()),
    )


@contextmanager
def session(db_path: Path | None = None):
    """短事务上下文。"""
    conn = connect(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def is_placeholder(role_id: int, role_name: str = "") -> bool:
    return role_id in PLACEHOLDER_ROLE_IDS or role_name in PLACEHOLDER_ROLE_NAMES


def log(conn: sqlite3.Connection, action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO audit_log(action, detail, created_at) VALUES (?,?,?)",
        (action, detail, now_iso()),
    )


def stats(conn: sqlite3.Connection) -> dict:
    """图片级 + 头部级统计。"""
    def one(sql: str, *args):
        r = conn.execute(sql, args).fetchone()
        return r[0] if r else 0

    def grouped(sql: str) -> dict:
        return {r[0]: r[1] for r in conn.execute(sql).fetchall()}

    return {
        # 基础
        "images_total": one("SELECT COUNT(*) FROM image"),
        "images_seed": one("SELECT COUNT(*) FROM image WHERE origin='seed'"),
        "images_new": one("SELECT COUNT(*) FROM image WHERE origin='new'"),
        "image_roles": one("SELECT COUNT(*) FROM image_role"),
        # 图片级派生状态
        "images_approved": one(f"SELECT COUNT(*) FROM image i WHERE {APPROVED_SQL}"),
        "images_pending_review": one(
            f"SELECT COUNT(*) FROM image i WHERE {PENDING_REVIEW_SQL}"),
        "images_deferred": one("SELECT COUNT(*) FROM image WHERE deferred=1"),
        "images_flagged": one("SELECT COUNT(*) FROM image WHERE flagged=1"),
        "images_unprepared": one(
            "SELECT COUNT(*) FROM image WHERE prepared_at IS NULL AND n_heads >= 0"),
        "images_failed": one("SELECT COUNT(*) FROM image WHERE n_heads < 0"),
        "images_with_crops": one(
            "SELECT COUNT(DISTINCT image_id) FROM head_crop"),
        "pending_by_source": grouped(
            f"SELECT i.source, COUNT(*) FROM image i WHERE {PENDING_REVIEW_SQL}"
            " GROUP BY i.source"),
        "pending_by_category": grouped(
            f"SELECT COALESCE(i.category,'unknown'), COUNT(*) FROM image i"
            f" WHERE {PENDING_REVIEW_SQL} GROUP BY COALESCE(i.category,'unknown')"),
        # 头部级
        "crops_total": one("SELECT COUNT(*) FROM head_crop"),
        "crops_pending": one(
            "SELECT COUNT(*) FROM head_crop WHERE review_status='pending'"),
        "crops_accepted": one(
            "SELECT COUNT(*) FROM head_crop WHERE review_status='accepted'"),
        "crops_deleted": one(
            "SELECT COUNT(*) FROM head_crop WHERE review_status='deleted'"),
        "roles_with_crops": one(
            "SELECT COUNT(DISTINCT assigned_role_id) FROM head_crop "
            "WHERE review_status='accepted'"),
    }


# ---------------------------------------------------------------- 队列查询

def _pending_ids_query(where_extra: str = "", limit: int | None = None,
                       order: str = "ASC") -> str:
    sql = (f"SELECT i.id FROM image i WHERE {PENDING_REVIEW_SQL} {where_extra}"
           f" ORDER BY i.id {order}")
    if limit is not None:
        sql += f" LIMIT {int(limit)}"
    return sql


def first_pending_review_id(conn: sqlite3.Connection) -> int | None:
    r = conn.execute(_pending_ids_query(limit=1)).fetchone()
    return int(r[0]) if r else None


def next_pending_review_ids(conn: sqlite3.Connection, after_image_id: int,
                            limit: int = 2, unprepared_only: bool = False
                            ) -> list[int]:
    extra = f"AND i.id > {int(after_image_id)}"
    if unprepared_only:
        extra += " AND i.prepared_at IS NULL"
    rows = conn.execute(_pending_ids_query(extra, limit=limit)).fetchall()
    return [int(r[0]) for r in rows]


def prev_pending_review_id(conn: sqlite3.Connection, before_image_id: int
                           ) -> int | None:
    rows = conn.execute(_pending_ids_query(
        f"AND i.id < {int(before_image_id)}", limit=1, order="DESC")).fetchall()
    return int(rows[0][0]) if rows else None


def prev_image_id(conn: sqlite3.Connection, before_image_id: int) -> int | None:
    """目录顺序上的上一张（不限审批状态），用于「返回上一张」。"""
    r = conn.execute(
        "SELECT id FROM image WHERE id < ? ORDER BY id DESC LIMIT 1",
        (int(before_image_id),)).fetchone()
    return int(r[0]) if r else None
