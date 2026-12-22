"""项目内轻量 ONNX Runtime 封装。

直接加载 hf_cache 中的模型文件并调用 onnxruntime，替代 imgutils 的运行时封装：
只依赖 numpy / PIL / onnxruntime，不再连带导入 torch / torchvision / cv2
（实测常驻内存约省 650MB，启动快 4~5 秒）。

模型文件由 scripts/fetch_models.py 下载到 <HF_HOME>/hub/ 下；本模块只做本地定位，
找不到时给出明确报错，不触发联网。
"""

from __future__ import annotations

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def hf_hub_dir() -> Path:
    """HF 缓存下的 hub 目录：优先读环境变量 HF_HOME（与 src.paths 保持一致）。"""
    home = os.environ.get("HF_HOME")
    base = Path(home) if home else PROJECT_ROOT / "hf_cache"
    return base / "hub"


def resolve_hf_file(cache_repo: str, remote_path: str, commit: str | None = None) -> Path:
    """定位 HF 缓存里的模型文件。

    依次尝试：显式 commit 目录 → refs/main 指向的快照 → 任意包含该文件的快照目录。
    找不到时抛 FileNotFoundError，提示运行 scripts/fetch_models.py。
    """
    base = hf_hub_dir() / cache_repo / "snapshots"
    candidates: list[Path] = []
    if commit:
        candidates.append(base / commit / remote_path)
    ref = base.parent / "refs" / "main"
    if ref.exists():
        try:
            rev = ref.read_text(encoding="utf-8").strip()
        except OSError:
            rev = ""
        if rev:
            candidates.append(base / rev / remote_path)
    for c in candidates:
        if c.exists():
            return c
    if base.is_dir():
        for snap in sorted(base.iterdir(), reverse=True):
            c = snap / remote_path
            if c.exists():
                return c
    raise FileNotFoundError(
        f"缺少模型文件: {base / '<snapshot>' / remote_path}\n"
        f"请先运行 python scripts/fetch_models.py 下载模型。"
    )


def ort_thread_count() -> int:
    """ONNX Runtime intra-op 线程数：RE1999_ORT_THREADS 优先，否则 min(4, CPU 核数)。"""
    raw = os.environ.get("RE1999_ORT_THREADS")
    if raw:
        try:
            return max(1, int(raw))
        except ValueError:
            pass
    return max(1, min(4, os.cpu_count() or 1))


def create_session(path: str | Path, threads: int | None = None):
    """创建 CPU 推理会话。

    - 关闭 CPU memory arena：长跑后 RSS 不会只涨不降
    - inter_op = 1、intra_op = 线程数：避免抢占，匹配 2 核服务器与桌面端
    - 开启全部图优化
    """
    import onnxruntime as ort

    options = ort.SessionOptions()
    options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    options.intra_op_num_threads = int(threads) if threads else ort_thread_count()
    options.inter_op_num_threads = 1
    options.enable_cpu_mem_arena = False
    return ort.InferenceSession(str(path), options, providers=["CPUExecutionProvider"])
