#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把上游 1999 服务中的角色信息同步到本地 SQLite 的 role 表。

运行时（审批台、打分页、识别服务）只读本地 role 表，不再实时请求 1999 接口，
因此上游离线或不启动时服务仍可正常使用。上游有变更时重新执行本脚本，
或在审批台点击角色选择器右上角的刷新按钮（POST /api/roles/refresh）即可。

接口：GET {R1999_ARCHIVE_API_BASE}/role/info?type=all&field_type=all
默认 base 为 http://127.0.0.1:1999，可用环境变量 R1999_ARCHIVE_API_BASE 覆盖。
"""

from __future__ import annotations

import json
import os
import urllib.request

from src.db import connect, now_iso

DEFAULT_BASE = "http://127.0.0.1:1999"
ROLE_PATH = "/role/info?type=all&field_type=all"


def resolve_base_url(base_url: str | None = None) -> str:
    return (base_url or os.environ.get("R1999_ARCHIVE_API_BASE")
            or DEFAULT_BASE).rstrip("/")


def fetch_roles(base_url: str | None = None, timeout: int = 20) -> list[dict]:
    """从上游拉取角色列表；失败抛出异常（调用方决定如何提示）。"""
    url = resolve_base_url(base_url) + ROLE_PATH
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    if payload.get("code") not in (None, 200):
        raise RuntimeError(f"上游接口返回错误: {payload.get('msg') or payload}")
    roles = (payload.get("data") or {}).get("role_list")
    if not isinstance(roles, list):
        raise RuntimeError("上游接口返回格式异常：缺少 data.role_list")
    return roles


def normalize_roles(raw: list[dict]) -> list[tuple]:
    """把上游角色整理成 role 表行；缺 id / 空名称的条目丢弃。"""
    rows = []
    now = now_iso()
    for item in raw:
        try:
            rid = int(item["id"])
            name = str(item.get("name") or "").strip()
        except Exception:
            continue
        if not name:
            continue
        rows.append((
            rid, name,
            item.get("camp") or "", item.get("race") or "", item.get("tags") or "",
            item.get("status"), item.get("created_time"), item.get("updated_time"), now,
        ))
    return rows


def sync_roles(base_url: str | None = None, timeout: int = 20) -> dict:
    """拉取上游角色并 upsert 到 role 表，返回同步统计。"""
    raw = fetch_roles(base_url, timeout=timeout)
    rows = normalize_roles(raw)
    conn = connect()
    try:
        with conn:
            conn.executemany(
                "INSERT INTO role(id, name, camp, race, tags, status, created_time,"
                " updated_time, synced_at) VALUES (?,?,?,?,?,?,?,?,?)"
                " ON CONFLICT(id) DO UPDATE SET name=excluded.name, camp=excluded.camp,"
                " race=excluded.race, tags=excluded.tags, status=excluded.status,"
                " created_time=excluded.created_time, updated_time=excluded.updated_time,"
                " synced_at=excluded.synced_at",
                rows,
            )
        total = conn.execute("SELECT COUNT(*) FROM role").fetchone()[0]
    finally:
        conn.close()
    return {"upstream": len(raw), "valid": len(rows), "total": int(total)}
