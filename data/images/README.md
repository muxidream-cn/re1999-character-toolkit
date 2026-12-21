# data/images 占位说明

图片资源不随仓库或 Release 分发。本目录只作为占位，仓库仅跟踪本说明文件（`.gitignore` 忽略此目录下其它内容）。

> **本数据集不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。**

请将自行获取的图片按如下布局放入本目录：

```text
data/images/
├─ art/
│  └─ official_art/        官方立绘（image.category='art', source='official_art'）
├─ scene/
│  ├─ vendor_cg/           第三方 CG（image.category='scene', source='vendor_cg'）
│  └─ wallpaper_total/     全量壁纸（image.category='scene', source='wallpaper_total'）
└─ crops/                  头部裁图（head_crop.crop_path 为文件名）
```

- 数据库里 `image.abs_path` 形如 `images/art/official_art/...`，改数据目录可用环境变量 `R1999_DATA_DIR`。
- 从旧布局迁移可用 `python scripts/relocate_dataset.py`。
- 目录布局与数据库字段说明见 [`docs/data.md`](../../docs/data.md)。

> 素材归版权方所有，仅用于研究，不随代码授权，也不随仓库或 Release 分发。
