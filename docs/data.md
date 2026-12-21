# 数据目录与数据库

## 目录布局

```text
data/                               可用 R1999_DATA_DIR 覆盖
├─ recognition.db                   SQLite 数据库
└─ images/
   ├─ art/official_art/...          官方立绘
   ├─ scene/vendor_cg/...           第三方 CG
   ├─ scene/wallpaper_total/...     全量壁纸
   └─ crops/                        头部裁图
```

> **本数据集不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。** 下表中的图片目录由使用者自行准备，仓库与 Release 只提供目录约定与占位说明。

- `image.abs_path`：相对 `data/`，如 `images/art/official_art/character/37/xxx.jpg`。
- `image.rel_path`：相对 `images/`，如 `art/official_art/character/37/xxx.jpg`。
- `head_crop.crop_path`：仅文件名，位于 `images/crops/`。
- 兼容旧库的绝对路径：`src.paths.resolve_image_path()` 对绝对路径原样返回。

## 数据库表

| 表 | 说明 |
| --- | --- |
| `image` | 图片主表：来源、路径、分类、检测状态（`prepared_at`/`n_heads`）与待定/标记 |
| `image_role` | 图片与角色多对多粗标注（`label_migrated` / `human_review` / `model_predicted`） |
| `head_crop` | 头部裁图表，训练数据正式来源；`review_status` 为 `pending/accepted/deleted`（软删除） |
| `role` | 上游角色库快照（`scripts/sync_upstream.py` 同步） |
| `audit_log` | 审批审计日志 |
| `review_progress` | 续审断点（预留，当前未启用） |
| `schema_comment` | 数据字典表（表/字段中文说明） |

所有表/字段中文注释同时写在 `CREATE TABLE` DDL 中（SQLite 会保留在 `sqlite_master.sql`），可在 Navicat 等工具中查看；`schema_comment` 表提供可直接查询的版本。注释的唯一来源是 `src/db/schema_comments.py`，修改后对已有库运行：

```bash
python scripts/apply_schema_comments.py
```

## 为什么数据库不随 Git 分发

`recognition.db` 是运行态文件（审批、软删除、标记、审计都会写入），且与图片数据强绑定。随 Git 分发会导致二进制 diff 冲突、仓库膨胀和库/图版本错配。因此：

- 仓库只保存 schema 与注释；空库由 `init_db()` 创建；
- 数据库放在本地 `data/` 下使用（可用 `R1999_DB` 或 `R1999_DATA_DIR` 指定位置）；
- 备份脚本/人工备份保留在本地，不提交（`.gitignore` 已忽略 `data/recognition.db*`）。
- 原始美术资产（立绘、CG、壁纸与裁图）不随仓库或 Release 分发，图片需自行从合法渠道获取。

## 从旧布局迁移

`scripts/relocate_dataset.py` 会把旧 `data/raw`、`data/vendor_cg`、壁纸目录与 `artifacts/head_labeling/crops` 复制到 `data/images/`，并更新数据库路径（先自动备份数据库）：

```bash
python scripts/relocate_dataset.py --dry-run
python scripts/relocate_dataset.py
```
