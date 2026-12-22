# 更新日志

本文件记录 `re1999-character-toolkit` 各版本的可交付变更。发布时由 CI 按 tag（`v<版本号>`）提取对应段落作为 GitHub Release 说明；版本号以根目录 `package.json` 的 `version` 为准。

## v0.2.0

### 新增

- 角色手动刷新：新增 `POST /api/roles/refresh`，从上游 1999 服务拉取最新角色写库并立即刷新内存缓存（上游不可用返回 502）；角色选择器标题行右侧新增「刷新」按钮，刷新中禁用，完成后按当前搜索词重载列表并 toast 提示结果
- `src/roles_sync.py`：抽出 `fetch_roles` / `normalize_roles` / `sync_roles`，`scripts/sync_upstream.py` 改为复用同一实现
- `scripts/fetch_vendor_cg_pending.py`：按 `vendor-r1999-wp/Filter.json` 补下未处理的 `story_atcg` 条目，多线程并发下载原图 PNG + 串行头部检测过滤，结果写入 `data/vendor_cg/manifest.jsonl` / `rejected.jsonl`，无角色图保存到 `raw/_untagged/`
- `src/onnx_runtime.py`：轻量 ONNX Runtime 封装，按 HF 缓存定位模型文件并创建 CPU 会话（关闭 memory arena，`inter_op=1`，`intra_op` 默认 `min(4, CPU 核数)`，可用 `RE1999_ORT_THREADS` 调整）

### 变更

- 头部检测与 CCIP 编码改为直接调用 ONNX Runtime，不再经过 `dghs-imgutils`：`src/detect` 内置 `HeadDetector` 复刻 `detect_heads` 预处理/后处理（与 re1999-archive 的 Rust 实现口径一致），`CCIPEncoder` 直接加载 `model_feat.onnx` 并按 `RE1999_CCIP_BATCH`（默认 8）分块推理；运行期不再导入 torch / torchvision / cv2，常驻内存约降 650MB、启动快 4~5 秒
- 推理并发与性能：`service` / `review` 共用全局可重入推理锁 `INFERENCE_LOCK`（复核与预取串行，避免抢核与内存峰值叠加）；`predict_image` 单张图头部只检测一次、多头裁图合并为一次前向、整图兜底候选复用最大头向量；`/api/predict`、`/api/test/upload` 改为同步函数交由 FastAPI 线程池执行，推理期间不再阻塞事件循环
- `requirements.txt` 移除 `dghs-imgutils`、`timm`、`huggingface-hub` 运行时依赖，`timm` / `torch` 改为 DINOv2 对照实验的可选注释项
- `LICENSE` 版权署名更新为 默默 (MoMo)

## v0.1.0

- 首次开源发布 `re1999-character-toolkit`：本地角色识别 API、人工复核工作台、SQLite 标注管理、训练/评估与 tag 驱动的发布链路
- 图片资源统一到 `data/images/{art,scene,crops}`，数据库改存相对数据目录的路径，支持 `R1999_DATA_DIR`；仓库与 Release 不含游戏原始美术资产，仅提供标注信息与模型产物
- 上游 1999 角色信息落库 `role` 表，新增 `scripts/sync_upstream.py`
- 上游 ONNX 模型（头部检测、CCIP）由 `scripts/fetch_models.py` 按固定提交下载并校验 SHA256，不随仓库分发
- 一键训练 `scripts/train_release.py`（Windows 双击 `start_train.bat`）：带裁图编码增量缓存，报告、结果与模型向量统一输出到 `release/`，服务默认直接读取 `release/review_embeddings.f32`
- 发布清单 `dist/manifest.json` 采用语义化版本，内含 `model` 元信息与锁定版本 tag 的资产地址；客户端从 `releases/latest/download/manifest.json` 获取最新清单并按 `sha256` 校验；`scripts/build_model_pack.py` 与 GitHub Actions 工作流负责打包与发布
- 补齐中英文 README、MIT 许可证与数据目录/版权说明
