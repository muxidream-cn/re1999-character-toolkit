"""把表/字段注释写入现有 SQLite 库（Navicat 可见）。

做两件事：
  1. 用带 /* 注释 */ 的规范 DDL 替换 sqlite_master 里业务表的建表语句文本
     （PRAGMA writable_schema，不动任何行数据；替换前先在内存库校验结构一致）；
  2. 执行 init_db：建 schema_comment 数据字典表并把全部注释同步进去。

用法：
    python scripts/apply_schema_comments.py            # 应用到 data/recognition.db
    python scripts/apply_schema_comments.py --dry-run  # 只校验、不写库
    python scripts/apply_schema_comments.py --db path/to/other.db
"""

from __future__ import annotations

import argparse
import re
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.db import DB_PATH, init_db  # noqa: E402
from src.db.schema_comments import BUSINESS_TABLES, DDL_STATEMENTS  # noqa: E402

# 表名 -> 规范 DDL
_TABLE_DDL: dict[str, str] = {
    re.search(r"CREATE TABLE IF NOT EXISTS (\w+)", stmt).group(1): stmt
    for stmt in DDL_STATEMENTS
}


def _clean(ddl: str) -> str:
    """去掉 IF NOT EXISTS 与结尾分号，保留多行排版（.schema / Navicat DDL 可读性）。"""
    sql = ddl.replace("CREATE TABLE IF NOT EXISTS", "CREATE TABLE", 1)
    return sql.strip().rstrip(";").strip()


def _signature(conn: sqlite3.Connection, table: str):
    info = [tuple(r)[1:] for r in conn.execute(f'PRAGMA table_info("{table}")')]
    fks = [tuple(r)[2:] for r in conn.execute(f'PRAGMA foreign_key_list("{table}")')]
    return info, fks


def _validate(conn: sqlite3.Connection, table: str, new_ddl: str) -> None:
    mem = sqlite3.connect(":memory:")
    mem.execute(new_ddl)
    if _signature(mem, table) != _signature(conn, table):
        raise SystemExit(f"[abort] {table}: 新 DDL 与现有表结构不一致，已中止")
    mem.close()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(DB_PATH))
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    db = Path(args.db)
    if not db.exists():
        raise SystemExit(f"数据库不存在：{db}")

    conn = sqlite3.connect(str(db), timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")

    updates: dict[str, str] = {}
    for table in BUSINESS_TABLES:
        new_sql = _clean(_TABLE_DDL[table])
        _validate(conn, table, new_sql)
        cur = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()["sql"]
        if cur != new_sql:
            updates[table] = new_sql
        print(f"[check] {table}: 结构一致，{'需更新 DDL' if cur != new_sql else 'DDL 已是最新'}")

    if args.dry_run:
        print(f"[dry-run] 共 {len(updates)} 张表待更新，未写库")
        conn.close()
        return

    backup = db.with_name(f"{db.name}.bak-schema-comments-{datetime.now():%Y%m%d-%H%M%S}")
    conn.close()
    shutil.copy2(db, backup)
    print(f"[backup] {backup}")

    conn = sqlite3.connect(str(db), timeout=30)
    conn.execute("PRAGMA foreign_keys = ON")
    old_ver = conn.execute("PRAGMA schema_version").fetchone()[0]
    conn.execute("PRAGMA writable_schema = ON")
    for table, sql in updates.items():
        conn.execute(
            "UPDATE sqlite_master SET sql=? WHERE type='table' AND name=?", (sql, table)
        )
        print(f"[ddl] {table}: 已写入注释版 DDL")
    conn.commit()
    conn.execute("PRAGMA writable_schema = OFF")
    conn.execute(f"PRAGMA schema_version = {old_ver + 1}")
    conn.commit()
    conn.close()

    init_db(db).close()
    print("[comments] schema_comment 已同步")

    # 复验
    conn = sqlite3.connect(str(db), timeout=30)
    print("[verify] integrity_check =", conn.execute("PRAGMA integrity_check").fetchone()[0])
    n = conn.execute("SELECT COUNT(*) FROM schema_comment").fetchone()[0]
    print(f"[verify] schema_comment 行数 = {n}")
    for table in BUSINESS_TABLES + ("schema_comment",):
        sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()[0]
        has = "/*" in sql
        cnt = conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]
        print(f"[verify] {table}: rows={cnt}, ddl_has_comment={has}")
    conn.close()


if __name__ == "__main__":
    main()
