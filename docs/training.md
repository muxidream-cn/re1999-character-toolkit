# 训练、评估与索引

## 数据来源

- 训练只读 SQLite：`head_crop.review_status='accepted'` 且 `assigned_role_id` 非空、非 `non_training`、排除占位角色。
- 裁图位于 `data/images/crops/<crop_path>`。
- 交叉验证按 `image_id` 分组（`GroupKFold`），同一张图的不同头部不会跨训练/验证集。

## 一键训练（推荐）

```bash
python scripts/train_release.py
# Windows 也可直接双击根目录 start_train.bat
# 可选：--splits 5 --batch 32 --version 0.1.0
# 可选：--no-encode-cache  强制全部裁图重新编码
```

该脚本串起 `scripts/train_from_review.py`（训练）与 `scripts/build_model_pack.py`（打包），**所有报告、训练结果与模型向量都输出到 `release/`**：

| 文件 | 说明 |
| --- | --- |
| `review_embeddings.f32` | CCIP 特征向量矩阵（N × 768，float32 小端裸数组，L2 归一化） |
| `review_labels.json` | 每条向量对应的 `role_id`、`crop_id`（运行时按 `crop_id` 从本地库补裁图路径） |
| `manifest.json` | 发布清单，含 `model` 元信息（编码器/维度/向量数/阈值）与各文件下载地址 |
| `metrics.json` | 交叉验证指标、胜出模型、训练集统计 |
| `predictions.json` | 验证集预测明细 |
| `report.md` | 训练报告（巡检结果） |

同时同步 `dist/manifest.json` 与 `reports/`，版本号取根目录 `package.json`。

线上服务默认读 `configs/default.yaml` 的 `review_model.dir: release`，**训练完重启服务即使用 `release/` 中的新向量**；缺失或编码器不匹配时回退到 `artifacts/index_all`。中间产物（含完整标签与 .npy）仍在 `artifacts/review_model/`，兼容旧目录。

### 裁图向量编码缓存

ONNX 编码占训练耗时的大头。`artifacts/review_model/encode_cache.npz`（约 10 MB，不入库）缓存每张已审批裁图的 CCIP 向量：

- 按 `crop_path + 文件大小 + mtime_ns` 命中，只编码新增或修改过的裁图；编码器名或输入尺寸变化时整份缓存失效。
- 首次启用时自动从已有 `embeddings.npy` + `labels.json` 引导生成缓存，无需先全量重编码。
- 传 `--no-encode-cache` 可跳过缓存、强制全部重编码。

发布到 GitHub Release 的流程见 [release.md](release.md)。

## 重建统一索引与评估

```bash
python scripts/build_index_all.py              # 输出 artifacts/index_all/
python scripts/evaluate_by_category.py         # 按来源类别评估
python scripts/evaluate.py --index-dir artifacts/index_all
```

索引直接读取 `image` + `image_role`（不再依赖 CSV 标注表），条目 `rel_path` 记录 `category|source|子路径`，例如：

- `art|official_art|character/37/xxx.jpg`
- `scene|wallpaper_total|wp/20230328_5.jpg`
- `scene|vendor_cg|cg/raw/星锑/cg_xingtiyaogun.png`

壁纸类只收录单角色图；占位角色（`未命名` id=202 / `id0`）不进入索引。

## 训练集导出

```bash
python scripts/export_training_set.py
```

导出 `accepted` 裁图与标签到 `data/training/`（本地使用，不入库）。
