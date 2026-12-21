# 更新日志

本文件记录 `re1999-character-toolkit` 各版本的可交付变更。发布时由 CI 按 tag（`v<版本号>`）提取对应段落作为 GitHub Release 说明；版本号以根目录 `package.json` 的 `version` 为准。

## v0.1.0

- 首次开源发布 `re1999-character-toolkit`：本地角色识别 API、人工复核工作台、SQLite 标注管理、训练/评估与 tag 驱动的发布链路
- 图片资源统一到 `data/images/{art,scene,crops}`，数据库改存相对数据目录的路径，支持 `R1999_DATA_DIR`；仓库与 Release 不含游戏原始美术资产，仅提供标注信息与模型产物
- 上游 1999 角色信息落库 `role` 表，新增 `scripts/sync_upstream.py`
- 上游 ONNX 模型（头部检测、CCIP）由 `scripts/fetch_models.py` 按固定提交下载并校验 SHA256，不随仓库分发
- 一键训练 `scripts/train_release.py`（Windows 双击 `start_train.bat`）：带裁图编码增量缓存，报告、结果与模型向量统一输出到 `release/`，服务默认直接读取 `release/review_embeddings.f32`
- 发布清单 `dist/manifest.json` 采用语义化版本，内含 `model` 元信息与锁定版本 tag 的资产地址；客户端从 `releases/latest/download/manifest.json` 获取最新清单并按 `sha256` 校验；`scripts/build_model_pack.py` 与 GitHub Actions 工作流负责打包与发布
- 补齐中英文 README、MIT 许可证与数据目录/版权说明
