# 上游角色接口与本地同步

运行时（识别服务、审批台、打分页）只读 SQLite 的 `role` 表，不会实时请求 1999 端口。上游接口只在需要更新角色资料时使用。

## 接口约定

- 地址：`{R1999_ARCHIVE_API_BASE}/role/info?type=all&field_type=all`，默认 `http://127.0.0.1:1999`。
- 返回：`{ "code": 200, "data": { "role_list": [ { "id", "name", "camp", "race", "tags", "status", "created_time", "updated_time" } ] } }`。
- 字段映射到 `role` 表：`id`、`name`、`camp`、`race`、`tags`、`status`、`created_time`、`updated_time`，并记录 `synced_at`。

## 同步命令

```bash
python scripts/sync_upstream.py
python scripts/sync_upstream.py --dry-run
python scripts/sync_upstream.py --base-url http://127.0.0.1:1999
```

- 按 `id` 幂等 upsert；上游已删除/弃用的角色保留在本地，`status` 由上游值决定（`0` 弃用、`4` 占位）。
- 服务层读取时过滤 `status IN (0, 4)`，占位角色「未命名」不会出现在选择列表里。

## 没有上游服务时

若上游不可用，可基于已有数据库生成基础 `role` 表（仅有 id 与名称，`camp/race/tags` 为空）：

```bash
python - <<'PY'
import sqlite3
from src.db import init_db, now_iso
conn = init_db()
now = now_iso()
rows = {}
for sql in [
    "SELECT role_id, role_name FROM image_role",
    "SELECT assigned_role_id, assigned_role_name FROM head_crop WHERE assigned_role_id IS NOT NULL",
]:
    for rid, name in conn.execute(sql):
        if rid is not None and name:
            rows[int(rid)] = name
with conn:
    conn.executemany(
        "INSERT INTO role(id, name, camp, race, tags, synced_at) VALUES (?,?,?,?,?,?)"
        " ON CONFLICT(id) DO NOTHING",
        [(rid, name, "", "", "", now) for rid, name in rows.items()],
    )
conn.close()
PY
```
