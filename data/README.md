# 数据目录说明

本目录随仓库只保留说明文件，**图片与数据库均不入库**。

> **本数据集不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。**

## 数据放置位置

把自行获取的图片按以下布局放到本目录（或通过 `R1999_DATA_DIR` 指向的目录）：

```text
data/
├─ recognition.db                  SQLite 数据库（本地运行态：审批状态、角色表与审计日志）
└─ images/
   ├─ art/official_art/...         官方立绘（用户自行获取）
   ├─ scene/vendor_cg/...          第三方 CG（用户自行获取）
   ├─ scene/wallpaper_total/...    全量壁纸（用户自行获取）
   └─ crops/                       头部裁图（head_crop.crop_path 引用文件名）
```

- 数据库 `image.abs_path` 存相对 `data/` 的路径（`images/art/official_art/...`），`image.rel_path` 存相对 `images/` 的路径。
- `head_crop.crop_path` 只存文件名，对应 `images/crops/<文件名>`。
- 仓库仅跟踪本文件与 `data/images/README.md`，其余内容被 `.gitignore` 忽略。
- 仓库与 Release 均不包含原始图片或裁图；仓库只提供标注信息与目录约定。

## 数据库为何不直接放进 Git

`recognition.db` 是运行态文件：每次审批、改框、软删除、标记都会写入，且与图片数据绑定。放进 Git 会导致：

- 每次审批都产生二进制 diff，多人协作极易冲突；
- 仓库随审批次数持续膨胀；
- 数据库与图片版本可能错配。

库结构、DDL 与字段注释都在 `src/db/`（`schema_comments.py` + `init_db()`），没有数据库时也能直接创建空库。

## 版权

图片、CG、壁纸及其裁图版权归《重返未来：1999》版权方所有，仅用于研究，不随本仓库代码授权，也不随 Git 仓库或 Release 分发；本项目不包含游戏原始美术资产，仅提供标注信息，图片需用户自行从合法渠道获取。
