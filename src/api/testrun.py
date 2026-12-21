"""识别测试：上传图片 / 指定本地文件夹遍历，直接用线上 kNN 模型跑识别。

与审批/打分页的区别：**不写数据库、不产生审批记录**，纯测试工具。
- 上传图片：保存到临时目录 `artifacts/test_cache/uploads/`（保留原字节），
  跑「头部检测 → CCIP 编码 → kNN 每角色最大余弦」返回每头候选；
  每个头的裁图存到 `artifacts/test_cache/crops/` 供页面展示。
- 文件夹：扫描指定目录（默认递归）列出图片，逐张按需识别；
  结果按 (路径, mtime, 大小, top_k) 在内存 LRU 缓存，重复点击秒回。
- 临时目录在 `.gitignore` 的 artifacts/ 下，不会进仓库。
"""

from __future__ import annotations

import hashlib
import io
import os
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path
from typing import Any
from urllib.parse import quote

from PIL import Image

from src.api.review import CROP_DIR
from src.api.service import RecognitionService

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TEST_CACHE_DIR = PROJECT_ROOT / "artifacts" / "test_cache"
UPLOAD_DIR = TEST_CACHE_DIR / "uploads"
CROP_OUT_DIR = TEST_CACHE_DIR / "crops"
for _d in (UPLOAD_DIR, CROP_OUT_DIR):
    _d.mkdir(parents=True, exist_ok=True)

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".idea", ".vscode", "dist"}
MAX_SCAN = 3000
CACHE_MAX = 300
MAX_UPLOAD_BYTES = 40 * 1024 * 1024

_predict_lock = threading.Lock()
_cache_lock = threading.Lock()
_result_cache: "OrderedDict[tuple, dict]" = OrderedDict()


# ---------------------------------------------------------------- 候选补充


def _enrich_candidates(cands: list[dict], svc: RecognitionService) -> list[dict]:
    """给 kNN 候选补上匹配训练裁图的缩略图与来源 id（供测试页展示"匹配到哪张图"）。"""
    knn = svc.review_knn
    meta_by_path: dict[str, dict] = {}
    if knn is not None:
        for ent in knn.labels:
            cp = str(ent.get("crop_path") or "")
            if cp:
                meta_by_path[cp] = {
                    "crop_id": ent.get("crop_id"),
                    "image_id": ent.get("image_id"),
                }
    out: list[dict] = []
    for c in cands:
        item = dict(c)
        mi = str(item.get("matched_image") or "")
        if mi.startswith("review|crop:"):
            cp = mi[len("review|crop:"):].strip()
            if cp and (CROP_DIR / cp).exists():
                item["matched_thumb_url"] = f"/api/scoring/thumb/{cp}"
                item["matched_crop_url"] = f"/crops/{cp}"
            meta = meta_by_path.get(cp)
            if meta:
                item["matched_crop_id"] = meta.get("crop_id")
                item["matched_image_id"] = meta.get("image_id")
        out.append(item)
    return out


def _model_info(svc: RecognitionService) -> dict:
    knn = svc.review_knn
    return {
        "judge_source": svc.judge_source,
        "n_vectors": int(knn.n_vectors) if knn is not None else len(svc.index.entries),
        "n_roles": int(len(knn.roles)) if knn is not None else len(
            {e.role_id for e in svc.index.entries}),
        "threshold": float(svc.threshold),
        "score_type": svc.score_type,
    }


def _recognize_pil(svc: RecognitionService, img: Image.Image, key: str,
                   top_k: int) -> dict:
    """跑一次识别并把每头裁图写入临时目录；不写数据库。"""
    t0 = time.perf_counter()
    with _predict_lock:
        result = svc.predict_image(img, top_k=top_k)

    heads: list[dict[str, Any]] = []
    for h in result["heads"]:
        crop_url = None
        if h.crop is not None:
            fn = f"{key}_h{h.head_index}.png"
            out = CROP_OUT_DIR / fn
            if not out.exists():
                tmp = out.with_name(out.name + ".tmp")
                h.crop.save(tmp, format="PNG")
                os.replace(tmp, out)
            crop_url = f"/test-cache/crops/{fn}"
        heads.append({
            "head_index": h.head_index,
            "bbox": [round(float(v), 5) for v in h.bbox],
            "area_ratio": round(float(h.area_ratio), 5),
            "crop_url": crop_url,
            "candidates": _enrich_candidates(h.candidates, svc),
        })

    return {
        "width": result["width"],
        "height": result["height"],
        "n_heads": result["n_heads"],
        "crop_mode": result["crop_mode"],
        "threshold": result["threshold"],
        "score_type": result["score_type"],
        "heads": heads,
        "whole_candidates": _enrich_candidates(result.get("whole_candidates") or [], svc),
        "elapsed_ms": int(round((time.perf_counter() - t0) * 1000)),
        "cached": False,
        "model": _model_info(svc),
    }


# ---------------------------------------------------------------- 上传


def recognize_upload(filename: str, raw: bytes, top_k: int = 5) -> dict:
    if not raw:
        raise ValueError("空文件")
    if len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("图片过大（超过 40MB）")
    try:
        img = Image.open(io.BytesIO(raw)).convert("RGB")
    except Exception:
        raise ValueError("无法解析图片")

    original = str(filename or "upload")
    ext = Path(original).suffix.lower()
    if ext not in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"):
        ext = ".png"
    uid = uuid.uuid4().hex[:16]
    save_path = UPLOAD_DIR / f"{uid}{ext}"
    if ext == ".png" and Path(original).suffix.lower() not in IMAGE_EXTS:
        # 源格式浏览器不认（如 tif/heic 经 PIL 解码后）：转存 PNG 原图
        tmp = save_path.with_name(save_path.name + ".tmp")
        img.save(tmp, format="PNG")
        os.replace(tmp, save_path)
    else:
        save_path.write_bytes(raw)

    svc = RecognitionService.get()
    res = _recognize_pil(svc, img, key=uid, top_k=top_k)
    res.update({
        "result_id": uid,
        "file_name": original,
        "image_url": f"/test-cache/uploads/{save_path.name}",
    })
    return res


# ---------------------------------------------------------------- 文件夹


def _norm_folder_path(path_str: str) -> Path:
    s = str(path_str or "").strip().strip('"').strip("'")
    if not s:
        raise ValueError("请填写文件夹路径")
    p = Path(os.path.expandvars(s)).expanduser()
    if not p.exists():
        raise FileNotFoundError(f"路径不存在：{s}")
    if not p.is_dir():
        raise ValueError(f"不是文件夹：{s}")
    return p.resolve()


def scan_folder(path_str: str, recursive: bool = True) -> dict:
    root = _norm_folder_path(path_str)
    files: list[Path] = []
    truncated = False
    if recursive:
        for cur, dirs, names in os.walk(root):
            dirs[:] = sorted(
                d for d in dirs if not d.startswith(".") and d not in SKIP_DIRS)
            for n in sorted(names):
                if n.startswith("."):
                    continue
                if Path(n).suffix.lower() in IMAGE_EXTS:
                    files.append(Path(cur) / n)
                    if len(files) >= MAX_SCAN:
                        truncated = True
                        break
            if truncated:
                break
    else:
        for n in sorted(os.listdir(root)):
            p = root / n
            if p.is_file() and p.suffix.lower() in IMAGE_EXTS:
                files.append(p)
                if len(files) >= MAX_SCAN:
                    truncated = True
                    break

    images = []
    for f in files:
        try:
            st = f.stat()
        except OSError:
            continue
        images.append({
            "rel_path": str(f.relative_to(root)).replace("\\", "/"),
            "path": str(f),
            "name": f.name,
            "size": int(st.st_size),
        })
    return {
        "dir": str(root),
        "recursive": bool(recursive),
        "total": len(images),
        "truncated": truncated,
        "images": images,
    }


def resolve_image_file(path_str: str) -> Path:
    s = str(path_str or "").strip()
    if not s:
        raise ValueError("缺少图片路径")
    p = Path(os.path.expandvars(s)).expanduser()
    if not p.exists() or not p.is_file():
        raise FileNotFoundError(f"图片不存在：{s}")
    if p.suffix.lower() not in IMAGE_EXTS:
        raise ValueError("不支持的图片格式")
    return p.resolve()


def recognize_file(path_str: str, top_k: int = 5) -> dict:
    p = resolve_image_file(path_str)
    try:
        st = p.stat()
    except OSError:
        raise FileNotFoundError("无法读取文件信息")
    cache_key = (str(p), int(st.st_mtime_ns), int(st.st_size), int(top_k))
    with _cache_lock:
        hit = _result_cache.get(cache_key)
        if hit is not None:
            _result_cache.move_to_end(cache_key)
            out = dict(hit)
            out["cached"] = True
            return out

    img = Image.open(p).convert("RGB")
    key = hashlib.sha1(
        f"{p}|{st.st_mtime_ns}|{st.st_size}".encode("utf-8")).hexdigest()[:16]
    svc = RecognitionService.get()
    res = _recognize_pil(svc, img, key=key, top_k=top_k)
    res.update({
        "result_id": key,
        "file_name": p.name,
        "image_url": f"/api/test/folder/image?path={quote(str(p), safe='')}",
    })
    with _cache_lock:
        _result_cache[cache_key] = res
        _result_cache.move_to_end(cache_key)
        while len(_result_cache) > CACHE_MAX:
            _result_cache.popitem(last=False)
    return dict(res)


def cache_stats() -> dict:
    """临时目录概况（页面页脚展示）。"""
    def dir_stat(d: Path) -> tuple[int, int]:
        if not d.exists():
            return 0, 0
        fs = [f for f in d.iterdir() if f.is_file()]
        return len(fs), sum(f.stat().st_size for f in fs)

    up_n, up_b = dir_stat(UPLOAD_DIR)
    cr_n, cr_b = dir_stat(CROP_OUT_DIR)
    return {
        "dir": str(TEST_CACHE_DIR.relative_to(PROJECT_ROOT)).replace("\\", "/"),
        "uploads": up_n,
        "crops": cr_n,
        "bytes": up_b + cr_b,
        "cached_results": len(_result_cache),
    }
