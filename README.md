# re1999-character-toolkit

《重返未来：1999》角色识别与人工复核工具包：本地角色识别 API、人工复核工作台、训练数据管理与模型发布链路。

Character recognition and human review toolkit for *Reverse: 1999*: a local recognition API, a Vue 3 review workbench, SQLite data management, retraining/evaluation and a tag-driven model release pipeline.

[English](README.en.md)

## 内容

- **识别服务**：CCIP 特征 + 头部检测裁剪 + kNN 重训模型判断，FastAPI 提供单图识别、候选排序与置信度。
- **复核工作台**：逐张图片、逐个头部确认角色，支持框选/改框/软删除/非训练标注/待定与标记，审批结果即训练数据。
- **打分与测试页**：`/score` 查看向量相似度与候选分布，`/test` 对任意图片或文件夹做识别测试。
- **训练与评估**：`scripts/train_release.py` 一键重训并把报告、结果与模型向量输出到 `release/`，服务直接读取；`scripts/build_index_all.py` 从数据库重建统一检索索引。
- **发布链路**：`package.json` 版本号驱动 tag，GitHub Actions 发布 `manifest.json`、巡检报告 `report.md` 与训练结果文件。

## 数据与版权声明

> **本数据集不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。**

- 游戏内美术素材（立绘、CG、壁纸及由其裁剪的头部图片）版权归《重返未来：1999》版权方所有，**仅用于研究，不随本仓库代码授权，也不随 GitHub 仓库或 Release 分发**。
- 仓库、Release 与数据目录中**不包含任何原始图片或裁图**；图片需使用者自行从合法渠道获取，并按下方 [数据目录](#数据目录) 的布局放入 `data/images/`。仓库只跟踪目录约定与占位说明 [`data/images/README.md`](data/images/README.md)。
- 本项目**仅提供标注信息与模型产物**：包括 SQLite 表结构/字段注释（`src/db/`）、标注字典、训练与评估产出的文本报告（`reports/`）以及发布清单（`dist/manifest.json`）。
- 数据库 `recognition.db` 是本地运行态文件（审批、软删除、审计都会写入），**不纳入 Git**，也不随仓库分发；库结构、建表 DDL 与注释全部在代码里（`src/db/`），空库可由 `init_db()` 直接创建。
- 上游 ONNX 模型（头部检测、CCIP）不随仓库分发，由 `dist/manifest.json` 中的链接指向 HuggingFace 固定提交，使用 `scripts/fetch_models.py` 下载并校验 SHA256。
- 识别模型文件（`review_embeddings.f32`、`review_labels.json`）不随仓库分发，下载地址同样写在发布清单 `dist/manifest.json` 中；模型元信息已并入清单 `model` 字段。

## 环境要求

- Python 3.12（推荐 3.12.x；onnxruntime 等依赖暂未有 3.13+ 的 wheel）
- Node.js 20+（构建前端）
- Windows / Linux / macOS 均可运行；仓库自带 Windows 一键启动脚本

## 快速开始

```bash
git clone https://github.com/muxidream-cn/re1999-character-toolkit.git
cd re1999-character-toolkit

# 1. Python 环境
python -m venv .venv
# Windows: .venv\Scripts\activate    Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt

# 2. 下载 ONNX 模型到 hf_cache（约 195 MB，固定提交 + SHA256 校验）
python scripts/fetch_models.py

# 3. 准备图片数据：自行从合法渠道获取图片，按下方数据目录布局放入 data/images/
#    （仓库与 Release 不包含游戏原始美术资产；数据库在首次启动时自动创建）

# 4. 构建前端（产物在 web/dist，由 FastAPI 托管）
cd web && npm install && npm run build && cd ..

# 5. 启动（首次加载模型约 6 秒）
python scripts/run_api.py
# 工作台 http://127.0.0.1:8000/  API 文档 http://127.0.0.1:8000/docs
```

Windows 也可直接双击 `start_review.bat`（等价于 `start_review.ps1`）：自动检查并构建前端、启动服务、打开浏览器，支持 `-Port`、`-LocalOnly`、`-ForceBuild`、`-SkipBuild`、`-NoBrowser`、`-Restart` 参数。

一键重训双击根目录 `start_train.bat`（等价于 `python scripts/train_release.py`）。

数据目录可用环境变量覆盖，便于把图片与数据库放在其他磁盘：

| 环境变量 | 说明 |
| --- | --- |
| `R1999_DATA_DIR` | 数据目录，默认 `./data`；需包含 `recognition.db` 与 `images/` |
| `R1999_DB` | 单独指定数据库文件路径（优先于 `R1999_DATA_DIR`） |
| `R1999_ARCHIVE_API_BASE` | 上游 1999 角色接口地址，默认 `http://127.0.0.1:1999` |
| `RE1999_ORT_THREADS` | ONNX Runtime 推理线程数，默认 4 |
| `HF_ENDPOINT` | 模型下载镜像，默认 `https://hf-mirror.com` |

更多变量见 [`.env.example`](.env.example)。

## 数据目录

```text
data/
├─ recognition.db                  SQLite 数据库（本地运行态，不入库）
└─ images/                         图片资源（用户自行获取，不入库）
   ├─ art/official_art/...         官方立绘（art）
   ├─ scene/vendor_cg/...          第三方 CG（scene）
   ├─ scene/wallpaper_total/...    全量壁纸（scene）
   └─ crops/                       已审批裁图（head_crop.crop_path 引用文件名）
```

- `data/images/` 是占位目录，仓库只跟踪 `data/images/README.md`，图片文件全部忽略；图片需自行从合法渠道获取后按上述分类放入。
- 数据库中的 `image.abs_path` 存相对数据目录的路径（`images/art/official_art/...`），`image.rel_path` 存相对 `images/` 的路径；`head_crop.crop_path` 只存文件名。整套目录可整体挪动而不破坏引用。
- 迁移工具：`scripts/relocate_dataset.py`（从旧布局复制到 `data/images` 并改写数据库路径，可 `--dry-run`）。

## 常用脚本

| 脚本 | 用途 |
| --- | --- |
| `scripts/run_api.py` | 启动识别 API + 复核工作台（FastAPI，默认 8000 端口） |
| `scripts/predict.py` | 命令行识别单张/多张图片 |
| `scripts/refresh_candidates.py` | 用当前线上模型重算待审头部候选缓存 |
| `scripts/fetch_models.py` | 下载 ONNX 模型到 `hf_cache` 并校验 SHA256 |
| `scripts/relocate_dataset.py` | 旧图片布局迁移到 `data/images` 并改写数据库路径 |
| `scripts/sync_upstream.py` | 从上游角色接口同步角色到 SQLite `role` 表 |
| `scripts/train_release.py` | 一键重训并打包，报告/结果/向量全部输出到 `release/`（服务直接读取） |
| `scripts/train_from_review.py` | 训练核心：用已审批裁图重训 kNN 模型，输出 `artifacts/review_model/` |
| `scripts/build_index_all.py` | 从数据库重建统一检索索引 `artifacts/index_all/` |
| `scripts/evaluate.py` / `evaluate_by_category.py` | 索引检索评估（整体 / 按来源类别） |
| `scripts/export_training_set.py` | 导出已审批裁图训练集 |
| `scripts/build_model_pack.py` | 生成发布清单 `dist/manifest.json`、同步 `reports/` 与 `release/` 资产 |
| `scripts/prepare_release.py` | CI 用：校验版本并收集 Release 资产 |
| `scripts/apply_schema_comments.py` | 把表/字段注释写入已有 SQLite 库 |

## 页面与 API

- `/` 复核工作台：逐图逐头审批，确认即写入 `head_crop` 与 `image_role`。
- `/score` 打分可视化：查看裁图与训练样本的相似度、角色分布。
- `/test` 识别测试：上传图片或扫描本地文件夹，不写数据库。

主要接口：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/health` | 服务、模型、索引与数据库状态 |
| GET | `/api/roles` | 角色列表（读 SQLite `role` 表，支持 `?q=` 搜索名称/阵营/种族/标签） |
| POST | `/api/predict` | 上传图片或库内图片识别 |
| GET | `/api/review/...` | 审批队列、图片详情、提交与重置 |
| GET | `/api/scoring/...` | 打分页数据与缩略图 |
| POST | `/api/test/...` | 识别测试 |

完整接口见运行后的 `/docs`（OpenAPI）。

## 训练与评估

```bash
# 一键训练：重训 + 打包，报告、结果与模型向量全部输出到 release/
# 训练完重启服务即使用 release/review_embeddings.f32
python scripts/train_release.py

# 重建统一索引
python scripts/build_index_all.py
python scripts/evaluate_by_category.py
```

训练中间目录固定为 `artifacts/review_model/`，裁图编码向量缓存在 `artifacts/review_model/encode_cache.npz`（下次只编码新增/改动的裁图）；最终产物与线上模型固定为 `release/`，不再使用 `v1/v2/v3` 命名；版本号只在根目录 `package.json` 维护。详见 [`docs/training.md`](docs/training.md)。

## 上游解耦

运行时只读本地 SQLite，不请求第三方端口。需要更新角色信息时，在上游服务可用时执行：

```bash
python scripts/sync_upstream.py
python scripts/sync_upstream.py --dry-run   # 只统计不写库
```

接口约定见 [`docs/upstream-api.md`](docs/upstream-api.md)。

## 发布流程

1. 修改 `package.json` 的 `version`，在 `CHANGELOG.md` 记录对应 `## v<版本号>` 段落。
2. 维护者本地运行 `python scripts/train_release.py`，产出 `release/` 并提交更新后的 `dist/manifest.json` 与 `reports/`。
3. 推送 tag `v<版本号>`：GitHub Actions 校验 tag 与 `package.json` 一致后创建 Release，上传 `manifest.json`、`report.md`、`metrics.json`、`predictions.json`，Release 说明取自 `CHANGELOG.md`。
4. 维护者本地运行 `python scripts/build_model_pack.py --upload v<版本号>`，把识别模型文件（`review_embeddings.f32`、`review_labels.json`）上传到该 Release；模型下载地址已在清单中。
5. ONNX 模型地址保持指向 HuggingFace 固定提交，不重复上传。

客户端获取：从 `releases/latest/download/manifest.json` 读最新清单，再按清单中锁定版本 tag 的 `files[].url` 下载并校验 `sha256`；资产不直连 `latest`，避免新 Release 补传模型前的短暂 404。

发布清单结构、资产命名与排查说明见 [`docs/release.md`](docs/release.md)。

## 目录结构

```text
re1999-character-toolkit/
├─ src/                    # api / db / detect / encoders / retrieval / paths
├─ scripts/                # 运行、审批、训练、评估、同步与发布脚本
├─ web/                    # Vue 3 + TypeScript + Vite 前端
├─ configs/                # default.yaml 等配置
├─ dist/                   # 发布清单 manifest.json（含模型元信息）
├─ reports/                # 巡检报告 report.md、metrics.json、predictions.json
├─ docs/                   # 数据、训练、发布与上游接口说明
├─ data/                   # 数据目录（不入库，图片由用户自行获取）
├─ artifacts/              # 本地训练/索引产物（不入库）
├─ hf_cache/               # 本地模型缓存（不入库）
├─ .github/workflows/      # Release 发布工作流
├─ CHANGELOG.md / LICENSE / README.md / README.en.md / requirements.txt / package.json
└─ start_review.bat / start_review.ps1 / start_train.bat
```

## 许可

- 代码与文档采用 [MIT License](LICENSE)。
- 上游 ONNX 模型遵循其原始仓库许可（`deepghs/anime_head_detection`、`deepghs/ccip_onnx`）。
- 《重返未来：1999》游戏素材版权归版权方所有，**不在 MIT 许可范围内**，仅用于研究，不随本仓库或 Release 分发。

## 已知限制

- 无脸/纯场景图无法可靠识别；场景图整体识别率低于立绘。
- 同一张多人图在旧索引中共享多个角色时向量重复，候选可能并列，需人工确认（审批台会显示共享标记）。
- 服务不做鉴权，只应在本机或可信内网使用，不要暴露到公网。
- 本项目不包含游戏原始美术资产；仓库不含图片与裁图，首次运行前需自行从合法渠道获取图片并按数据目录布局放置。
