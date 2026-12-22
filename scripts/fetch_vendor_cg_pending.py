#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""补齐 vendor-r1999-wp 标注库中未下载的 story_atcg 原图。

与 archive/scripts/fetch_r9wallpaper.py 的区别：
  1. 不按角色标注过滤——补的是库里无角色标注的 story_atcg（如 4.2 新版本）
  2. 下载原图 PNG（与已有 manifest 保持一致），不是缩略图
  3. 无角色标注的图统一存到 raw/_untagged/<文件名>.png
  4. 头部检测改用项目自带的 src.detect.detect_heads（ONNX，不依赖 imgutils）
  5. 多线程并发下载（--workers，默认 6），检测在主线程串行执行

断点续传：manifest.jsonl / rejected.jsonl 里出现过的文件跳过；
磁盘已存在但未入库的文件只补做检测，不重新下载。

用法：
  python scripts/fetch_vendor_cg_pending.py --dry-run          # 只看统计
  python scripts/fetch_vendor_cg_pending.py --limit 5          # 先试 5 张
  python scripts/fetch_vendor_cg_pending.py                    # 全量补齐
"""

from __future__ import annotations

import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import argparse
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path as P

VENDOR = PROJECT_ROOT.parent / "vendor-r1999-wp"
FILTER_JSON = VENDOR / "Filter.json"

IMG_BASE = "https://img.r9wallpaper.org/"
OUT_ROOT = PROJECT_ROOT / "data" / "images" / "scene" / "vendor_cg"
RAW_OUT = OUT_ROOT / "raw"
UNTAGGED_DIR = "_untagged"
MANIFEST = PROJECT_ROOT / "data" / "vendor_cg" / "manifest.jsonl"
REJECT = PROJECT_ROOT / "data" / "vendor_cg" / "rejected.jsonl"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def safe_name(s: str) -> str:
    bad = '<>:"/\\|?*'
    return ("".join("_" if c in bad else c for c in s).strip(" .")) or "unknown"


def version_of(file_path: str) -> str:
    parts = P(file_path).parts
    for p in parts[:-1]:
        if p and p[0].isdigit() and ("_" in p or "." in p):
            return p.replace("_", ".")
    return ""


def load_done() -> set[str]:
    done: set[str] = set()
    for path in (MANIFEST, REJECT):
        if path.exists():
            with path.open(encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        done.add(json.loads(line)["file"])
    return done


def load_pending() -> list[dict]:
    data = json.loads(FILTER_JSON.read_text(encoding="utf-8"))
    done = load_done()
    return [e for e in data if "story_atcg" in e["file"] and e["file"] not in done]


def fetch(url: str, timeout: int = 120, retries: int = 3) -> bytes | None:
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Referer": "https://r9wallpaper.org/"})
    last_err = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last_err = f"HTTP {e.code}"
        except Exception as e:
            last_err = type(e).__name__
        if attempt < retries - 1:
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"下载失败({last_err})")


def head_detect_ok(path: P) -> tuple[bool, str]:
    """与上次抓取相同的判定：至少一个头，且最大头面积占比 >= 1%。"""
    try:
        from PIL import Image
        from src.detect import detect_heads
        img = Image.open(path).convert("RGB")
        heads = detect_heads(img)
        if not heads:
            return False, "no_head"
        b = heads[0][0]
        head_area = (b[2] - b[0]) * (b[3] - b[1])
        ratio = head_area / (img.width * img.height)
        if ratio < 0.01:
            return False, f"head_too_small({ratio:.4f})"
        return True, "ok"
    except Exception as e:
        return False, f"detect_error:{type(e).__name__}"


def download_one(it: dict, dest_dir: P, interval: float) -> tuple[dict, str, str]:
    """下载单张。返回 (item, 状态, 说明)，状态：exists / ok / fail。"""
    fname = safe_name(it["file"].split("/")[-1])
    dest = dest_dir / fname
    if dest.exists() and dest.stat().st_size > 0:
        return it, "exists", ""
    url = IMG_BASE + it["file"]
    try:
        body = fetch(url)
    except Exception as e:
        return it, "fail", f"net:{str(e)[:30]}"
    if body is None:
        return it, "fail", "http_fail"
    tmp = dest.with_suffix(dest.suffix + ".part")
    tmp.write_bytes(body)
    tmp.replace(dest)
    if interval > 0:
        time.sleep(interval)
    return it, "ok", str(len(body))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--workers", type=int, default=6,
                    help="并发下载线程数，默认 6")
    ap.add_argument("--interval", type=float, default=0.2,
                    help="每个线程每张下载后的间隔秒数，默认 0.2")
    ap.add_argument("--no-face-filter", action="store_true",
                    help="关闭面部检测过滤")
    args = ap.parse_args()

    if not FILTER_JSON.exists():
        raise SystemExit(f"找不到标注库: {FILTER_JSON}")

    items = load_pending()
    print("=" * 68)
    print("补齐 r9wallpaper 未下载的 story_atcg 原图")
    print("=" * 68)
    print(f"标注库: {FILTER_JSON}")
    print(f"待处理: {len(items)} 张（原图 PNG，约 2.3MB/张）")
    print(f"保存目录: {OUT_ROOT / 'raw' / UNTAGGED_DIR}")
    print(f"并发: {args.workers} 线程，间隔 {args.interval}s")

    if args.limit:
        items = items[: args.limit]
        print(f"限制本次处理: {len(items)} 张")

    if args.dry_run:
        print("\n== 前 5 条预览 ==")
        for it in items[:5]:
            print(f"  {version_of(it['file']) or '-':>4}  {it['file']}")
        return 0

    dest_dir = RAW_OUT / UNTAGGED_DIR
    dest_dir.mkdir(parents=True, exist_ok=True)
    MANIFEST.parent.mkdir(parents=True, exist_ok=True)

    # ---------- 阶段一：并发下载 ----------
    print("\n[1/2] 并发下载 ...", flush=True)
    dl_ok = dl_exists = dl_fail = 0
    fail_reasons: Counter[str] = Counter()
    t0 = time.time()
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futs = [pool.submit(download_one, it, dest_dir, args.interval) for it in items]
        for i, fut in enumerate(as_completed(futs), 1):
            _, status, info = fut.result()
            if status == "ok":
                dl_ok += 1
            elif status == "exists":
                dl_exists += 1
            else:
                dl_fail += 1
                fail_reasons[info] += 1
            if i % 20 == 0 or i == len(futs):
                print(f"  下载 {i}/{len(futs)}  新下{dl_ok} 已有{dl_exists} 失败{dl_fail}"
                      f"  用时{time.time() - t0:.0f}s", end="\r", flush=True)
    print()

    # ---------- 阶段二：头部检测入库 ----------
    print("[2/2] 头部检测与入库 ...", flush=True)
    ok = rejected = missing = 0
    reasons: Counter[str] = Counter()
    man = MANIFEST.open("a", encoding="utf-8")
    rej = REJECT.open("a", encoding="utf-8")
    try:
        for idx, it in enumerate(items, 1):
            fname = safe_name(it["file"].split("/")[-1])
            dest = dest_dir / fname
            if not dest.exists():
                missing += 1
                continue

            if not args.no_face_filter:
                passed, why = head_detect_ok(dest)
                if not passed:
                    rejected += 1
                    reasons[why.split("(")[0]] += 1
                    rej.write(json.dumps({
                        "file": it["file"],
                        "roles": [],
                        "saved_as": str(dest.relative_to(OUT_ROOT)),
                        "reason": why,
                    }, ensure_ascii=False) + "\n")
                    rej.flush()
                    dest.unlink(missing_ok=True)
                    if idx % 10 == 0:
                        print(f"  检测 {idx}/{len(items)}  入库{ok} 剔除{rejected}",
                              end="\r", flush=True)
                    continue

            ok += 1
            man.write(json.dumps({
                "file": it["file"],
                "url": IMG_BASE + it["file"],
                "roles": [],
                "kind": "atcg",
                "version": version_of(it["file"]),
                "saved_as": str(dest.relative_to(OUT_ROOT)),
                "bytes": dest.stat().st_size,
            }, ensure_ascii=False) + "\n")
            man.flush()
            if idx % 10 == 0:
                print(f"  检测 {idx}/{len(items)}  入库{ok} 剔除{rejected}",
                      end="\r", flush=True)
    finally:
        man.close()
        rej.close()
    print()

    print("=" * 68)
    print(f"下载: 新下 {dl_ok} | 已有 {dl_exists} | 失败 {dl_fail}")
    print(f"检测: 入库 {ok} | 剔除(无面部) {rejected} | 缺失 {missing}")
    if fail_reasons:
        print("下载失败原因:")
        for k, v in fail_reasons.most_common():
            print(f"  {k}: {v}")
    if reasons:
        print("剔除原因:")
        for k, v in reasons.most_common():
            print(f"  {k}: {v}")
    print(f"\n图片目录: {dest_dir}")
    print(f"清单: {MANIFEST}")
    print(f"剔除记录: {REJECT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
