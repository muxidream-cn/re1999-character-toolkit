# 发布流程与清单说明

## 发布物范围

- **本数据集不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。** 仓库与 Release 均不含立绘、CG、壁纸与裁图。
- Release 资产只包含：模型清单 `manifest.json`、巡检报告 `report.md`、训练结果文件（`metrics.json`、`predictions.json`）以及识别模型二进制（`review_embeddings.f32`、`review_labels.json`）。
- 上游 ONNX 模型不在 Release 中上传，清单直接指向 HuggingFace 固定提交。

## 版本号

- 唯一版本源：根目录 `package.json` 的 `version`（语义化版本，如 `0.1.0`）。
- tag 必须为 `v<version>`；GitHub Actions 与 `scripts/prepare_release.py` 都会校验，不一致直接失败。
- 模型目录与清单不再使用 `review_model_v1/v2/v3` 之类的命名：训练中间目录固定为 `artifacts/review_model/`，最终产物与线上模型固定为 `release/`，清单内识别文件路径固定为 `review_model/{review_embeddings.f32,review_labels.json}`（文件名与 Release 平铺资产名一致），模型元信息（编码器、维度、向量数、阈值等）并入清单的 `model` 字段，版本只体现在 `version` 字段与 tag 上。

## 本地准备（维护者）

```bash
# 一键训练并打包：报告、结果与模型向量全部输出到 release/
python scripts/train_release.py
```

该脚本依次运行 `scripts/train_from_review.py` 与 `scripts/build_model_pack.py`，会：

- 在 `release/`（不入库）生成全部资产：`manifest.json`、`report.md`、`metrics.json`、`predictions.json`、`review_embeddings.f32`、`review_labels.json`；
- `review_embeddings.f32` 为 `[N, dim]` float32 小端裸向量，`review_labels.json` 为逐行对应的 `role_id` / `crop_id`；
- 把 `report.md`、`metrics.json`、`predictions.json` 同步到 `reports/`（入库），把 `manifest.json` 同步到 `dist/`（入库）。

训练完重启服务，即直接使用 `release/` 中的向量（见 `configs/default.yaml` 的 `review_model.dir`）。只重新打包不重训时可单独运行 `python scripts/build_model_pack.py`。

## 打 tag 与 CI 发布

```bash
git tag v0.1.0
git push origin v0.1.0
```

`.github/workflows/release.yml`：

1. 构建前端做校验（`web/`：`npm ci && npm run build`）；
2. `scripts/prepare_release.py` 校验 tag、`package.json`、`dist/manifest.json` 的版本与 `model` 字段一致，并确认识别模型下载地址锁定当前仓库与 tag；
3. 创建 GitHub Release 并上传 `release/` 下的文本资产：
   - `manifest.json`
   - `report.md`（巡检报告）
   - `metrics.json`、`predictions.json`（训练结果文件）
4. Release 说明取自 `CHANGELOG.md` 中 `## v<version>` 段落。

## 上传模型二进制（维护者，Release 创建后）

模型二进制不随仓库分发，CI 也拿不到这些文件，因此由维护者在本地补传：

```bash
python scripts/build_model_pack.py --upload v0.1.0
# 等价于：
gh release upload v0.1.0 release/review_embeddings.f32 \
  release/review_labels.json --clobber
```

ONNX 模型不重复上传：清单中的 `url` 指向 HuggingFace 固定提交（`hf-mirror.com/deepghs/...`），下载后按 `sha256` 校验。

## 客户端获取方式

1. 从 `https://github.com/<repo>/releases/latest/download/manifest.json` 获取**最新上线版本**的清单（自动跟随最新 Release，无需写死版本号）。
2. 按 `files[].url` 下载各文件并逐个校验 `sha256`：识别模型（`review_embeddings.f32`、`review_labels.json`）的 URL 锁定清单 `version` 对应的 tag（`releases/download/v<version>/...`），ONNX 指向 HuggingFace 固定提交。

清单读 `latest`、资产锁版本的好处：新 Release 创建后维护者还需手工补传模型二进制，资产不直连 `latest` 可避免补传完成前的短暂 404，以及旧清单配新资产导致的 sha256 错配。

## 清单格式

`manifest.json` 结构如下：

```json
{
  "version": "0.1.0",
  "generatedAt": "2026-12-21T08:32:30.623Z",
  "totalBytes": 204962243,
  "model": {
    "encoder": "ccip-caformer-24-randaug-pruned",
    "dim": 768,
    "nVectors": 3265,
    "threshold": 0.178475,
    "builtAt": "2026-12-19T21:08:29",
    "headModel": "head_detect_v2.0_s",
    "ccipSize": 384
  },
  "files": [
    {
      "path": "models/head_detect_v2.0_s/model.onnx",
      "url": "https://hf-mirror.com/...",
      "bytes": 44585386,
      "sha256": "..."
    },
    {
      "path": "review_model/review_embeddings.f32",
      "url": "https://github.com/muxidream-cn/re1999-character-toolkit/releases/download/v0.1.0/review_embeddings.f32",
      "bytes": 10030080,
      "sha256": "..."
    }
  ]
}
```

- `model`：识别模型的元信息，替代原先独立分发的 `model_meta.json`；与 `version` 不重复。
- `path`：包内相对路径，客户端按此落盘（`models/...`、`review_model/...`）。
- `url`：全部为绝对下载地址。识别模型锁定本清单 `version` 对应 tag 的 Release 资产（平铺文件名，与 `path` 的文件名一致，仅少了 `review_model/` 目录前缀）；ONNX 指向 HuggingFace 固定提交。

## 仓库 About 建议

GitHub 仓库 `muxidream-cn/re1999-character-toolkit` 的 Description 建议与 `package.json` 保持一致：

> Character recognition and human review toolkit for Reverse: 1999: local recognition API, review workbench, SQLite data management, retraining/evaluation and a tag-driven model release pipeline.

Topics 建议：`reverse-1999`、`character-recognition`、`image-retrieval`、`onnx`、`fastapi`、`vue3`、`human-in-the-loop`。

## 排查

| 现象 | 原因与处理 |
| --- | --- |
| CI 报 tag 与 package.json 不一致 | 先改 `package.json` 的 `version`，重新生成清单并提交后再打 tag |
| CI 报 manifest version 不一致 | 本地重跑 `python scripts/build_model_pack.py` 并提交 `dist/`、`reports/` |
| 客户端下载 404 | 确认已执行 `--upload` 补传识别模型文件，且 Release 中资产名与清单 `url` 一致 |
| ONNX 下载失败 | 用 `python scripts/fetch_models.py --force` 重试，或设置其他 `HF_ENDPOINT` |
