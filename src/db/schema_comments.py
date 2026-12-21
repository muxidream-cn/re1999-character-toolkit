"""SQLite 结构注释：表/视图说明 + 字段备注的唯一事实来源。

SQLite 没有 `COMMENT ON TABLE/COLUMN`，注释按两条路径落地：
  1. 以 `/* ... */` 写进 CREATE TABLE 的 DDL 文本（SQLite 原样保存在
     sqlite_master.sql），在 Navicat「设计表 / DDL」、`.schema` 中可见；
  2. 同步进 `schema_comment` 表，在 Navicat 里直接打开该表即可当数据字典看。

原则：注释里不要出现 `*/`；DDL 用块注释而不是 `--`，避免 ALTER TABLE
ADD COLUMN 拼接语句时把新列注释掉。
"""

from __future__ import annotations

from typing import Iterator

# ---------------------------------------------------------------------------
# 单表 CREATE TABLE DDL（带注释）。列顺序/约束必须与线上库一致，
# 脚本 scripts/apply_schema_comments.py 会先做 table_info 校验再写回。
# ---------------------------------------------------------------------------

IMAGE_DDL = """CREATE TABLE IF NOT EXISTS image /* 图片主表：每行一张入库待复核图片，记录来源、路径、分类与头部检测状态；图片级审批状态由 prepared_at / n_heads 与 head_crop 派生，不落库 */ (
    id          INTEGER PRIMARY KEY,            /* 图片ID，自增主键 */
    origin      TEXT NOT NULL,                  /* 入库来源：seed=照搬已有数据 | new=审批新增 */
    source      TEXT NOT NULL,                  /* 图片来源：official_art=官方立绘 | vendor_cg=第三方CG | wallpaper_total=全量壁纸 | manual=人工添加 */
    abs_path    TEXT NOT NULL,                  /* 图片路径，相对数据目录 data/（形如 images/art/official_art/...）；兼容旧库绝对路径 */
    rel_path    TEXT,                           /* 图片相对 images/ 的路径（category/source/子路径） */
    file_name   TEXT NOT NULL,                  /* 文件名（含扩展名） */
    width       INTEGER,                        /* 图片宽度（像素） */
    height      INTEGER,                        /* 图片高度（像素） */
    file_hash   TEXT,                           /* 文件内容哈希，用于去重（非空时唯一） */
    category    TEXT,                           /* 图片分类：art=立绘 | scene=场景 */
    crop_status TEXT,                           /* 旧流程遗留的粗标注字段，当前全为 NULL，仅作参考 */
    n_heads     INTEGER DEFAULT 0,              /* 检出的头部数量：0=未检出 | 负数=解码或检测失败 */
    created_at  TEXT NOT NULL,                  /* 入库时间（UTC ISO8601） */
    prepared_at TEXT,                           /* 头部检测完成时间（UTC ISO8601）；NULL=尚未检测 */
    deferred    INTEGER NOT NULL DEFAULT 0,     /* 是否待定：1=待定（暂不进入待审队列） | 0=否 */
    flagged     INTEGER NOT NULL DEFAULT 0      /* 是否被标记：1=已标记（人工重点复查） | 0=否 */
)"""

IMAGE_ROLE_DDL = """CREATE TABLE IF NOT EXISTS image_role /* 图片-角色关联表：图片级粗标注，一张图可关联多个角色，来源含迁移标注、人工复核、模型预测 */ (
    image_id  INTEGER NOT NULL REFERENCES image(id) ON DELETE CASCADE, /* 图片ID，关联 image.id（删除图片时级联删除） */
    role_id   INTEGER NOT NULL,                 /* 角色ID；0 / 202 等占位ID表示「未命名」即无角色 */
    role_name TEXT NOT NULL,                    /* 角色名称（冗余存储，便于直接查询） */
    source    TEXT,                             /* 标注来源：label_migrated=原标注迁移 | human_review=人工审批 | model_predicted=模型预测 */
    PRIMARY KEY (image_id, role_id)
)"""

HEAD_CROP_DDL = """CREATE TABLE IF NOT EXISTS head_crop /* 头部裁图表：训练数据核心表，每个被检出或人工框选的头部一行；删除框选为软删除，行与裁图保留 */ (
    id            INTEGER PRIMARY KEY,          /* 裁图ID，自增主键 */
    image_id      INTEGER NOT NULL REFERENCES image(id) ON DELETE CASCADE, /* 所属图片ID，关联 image.id（删除图片时级联删除） */
    head_index    INTEGER,                      /* 自动检测序号（从 0 起）；手动框选为 NULL */
    bbox_x        REAL NOT NULL,                /* 框左上角 X，归一化到 0~1 */
    bbox_y        REAL NOT NULL,                /* 框左上角 Y，归一化到 0~1 */
    bbox_w        REAL NOT NULL,                /* 框宽度，归一化到 0~1 */
    bbox_h        REAL NOT NULL,                /* 框高度，归一化到 0~1 */
    crop_path     TEXT NOT NULL,                /* 裁图文件名，位于 data/images/crops/ 下 */
    detector      TEXT,                         /* 框来源：auto=自动检测 | manual=人工框选 */
    area_ratio    REAL,                         /* 框面积占原图面积的比例（0~1） */
    review_status TEXT NOT NULL DEFAULT 'pending', /* 审核状态：pending=待审 | accepted=已确认 | deleted=已删除（软删除） */
    assigned_role_id   INTEGER,                 /* 人工确认的角色ID */
    assigned_role_name TEXT,                    /* 人工确认的角色名 */
    confidence    TEXT,                         /* 人工标注置信度：high / medium / low */
    pred_top1_role_id     INTEGER,              /* 模型预测 Top-1 角色ID */
    pred_top1_similarity  REAL,                 /* 模型预测 Top-1 相似度 */
    note          TEXT,                         /* 备注 */
    reviewed_at   TEXT,                         /* 审核完成时间（UTC ISO8601） */
    created_at    TEXT NOT NULL,                /* 创建时间（UTC ISO8601） */
    candidates_json TEXT,                       /* Top-5 候选缓存（JSON 数组：role_id / role_name / similarity_percent / confidence_percent / score_raw / matched_image / tie_count） */
    non_training  INTEGER NOT NULL DEFAULT 0    /* 是否仅图片信息标注：1=不用于角色识别训练 | 0=用于训练 */
)"""

REVIEW_PROGRESS_DDL = """CREATE TABLE IF NOT EXISTS review_progress /* 复核进度表：记录复核断点（最后停留的图片/裁图），用于续审；当前未启用，表为空 */ (
    id           INTEGER PRIMARY KEY,           /* 进度记录ID，自增主键 */
    image_id     INTEGER NOT NULL,              /* 最后停留的图片ID，关联 image.id（无外键约束） */
    last_crop_id INTEGER,                       /* 最后停留的裁图ID，关联 head_crop.id */
    updated_at   TEXT NOT NULL                  /* 最后更新时间（UTC ISO8601） */
)"""

AUDIT_LOG_DDL = """CREATE TABLE IF NOT EXISTS audit_log /* 审批审计日志：记录人工审核与数据变更动作，用于追溯 */ (
    id         INTEGER PRIMARY KEY,             /* 日志ID，自增主键 */
    action     TEXT NOT NULL,                   /* 动作类型：review_commit / review_confirm / review_delete_box / image_flags / image_reset / manual_box / head_non_training / merge_alias_role 等 */
    detail     TEXT,                            /* 动作详情（文本或 JSON） */
    created_at TEXT NOT NULL                    /* 动作发生时间（UTC ISO8601） */
)"""

ROLE_DDL = """CREATE TABLE IF NOT EXISTS role /* 角色表：上游角色库的本地快照，由 scripts/sync_upstream.py 从 1999 接口同步；运行时只读本表，上游离线也能用 */ (
    id           INTEGER PRIMARY KEY,           /* 角色ID（沿用上游 ID） */
    name         TEXT NOT NULL,                 /* 角色名称 */
    camp         TEXT,                          /* 阵营 */
    race         TEXT,                          /* 种族 */
    tags         TEXT,                          /* 别名 / 标签 */
    status       INTEGER,                       /* 上游状态：1/2=正常 | 4=占位（未命名） | 0=已弃用 */
    created_time TEXT,                          /* 上游创建时间 */
    updated_time TEXT,                          /* 上游更新时间 */
    synced_at    TEXT NOT NULL                  /* 最近同步时间（UTC ISO8601） */
)"""

SCHEMA_COMMENT_DDL = """CREATE TABLE IF NOT EXISTS schema_comment /* 数据字典表：存放本库所有表/视图及字段的中文说明（SQLite 无原生注释元数据，用本表在 Navicat 等工具中直接查看） */ (
    id          INTEGER PRIMARY KEY,            /* 主键ID，自增 */
    object_type TEXT NOT NULL DEFAULT 'table',  /* 对象类型：table=表 | view=视图 */
    object_name TEXT NOT NULL,                  /* 表名或视图名 */
    column_name TEXT NOT NULL DEFAULT '',       /* 字段名；空字符串表示对象级（表/视图）说明 */
    comment     TEXT NOT NULL,                  /* 说明内容 */
    UNIQUE (object_type, object_name, column_name)
)"""

DDL_STATEMENTS: list[str] = [
    IMAGE_DDL,
    IMAGE_ROLE_DDL,
    HEAD_CROP_DDL,
    REVIEW_PROGRESS_DDL,
    AUDIT_LOG_DDL,
    ROLE_DDL,
    SCHEMA_COMMENT_DDL,
]

# 业务表（不含 schema_comment 自身）；线上 DDL 回写只处理这几张
BUSINESS_TABLES: tuple[str, ...] = (
    "image", "image_role", "head_crop", "review_progress", "audit_log", "role",
)

# ---------------------------------------------------------------------------
# 注释数据：object_name -> (object_type, 对象说明, {字段: 备注})
# ---------------------------------------------------------------------------

_IMAGE_COLUMNS = {
    "id": "图片ID，自增主键",
    "origin": "入库来源：seed=照搬已有数据 | new=审批新增",
    "source": "图片来源：official_art=官方立绘 | vendor_cg=第三方CG | wallpaper_total=全量壁纸 | manual=人工添加",
    "abs_path": "图片路径，相对数据目录 data/（形如 images/art/official_art/...）；兼容旧库绝对路径",
    "rel_path": "图片相对 images/ 的路径（category/source/子路径）",
    "file_name": "文件名（含扩展名）",
    "width": "图片宽度（像素）",
    "height": "图片高度（像素）",
    "file_hash": "文件内容哈希，用于去重（非空时唯一）",
    "category": "图片分类：art=立绘 | scene=场景",
    "crop_status": "旧流程遗留的粗标注字段，当前全为 NULL，仅作参考",
    "n_heads": "检出的头部数量：0=未检出 | 负数=解码或检测失败",
    "created_at": "入库时间（UTC ISO8601）",
    "prepared_at": "头部检测完成时间（UTC ISO8601）；NULL=尚未检测",
    "deferred": "是否待定：1=待定（暂不进入待审队列） | 0=否",
    "flagged": "是否被标记：1=已标记（人工重点复查） | 0=否",
}

COMMENTS: dict[str, tuple[str, str, dict[str, str]]] = {
    "image": (
        "table",
        "图片主表：每行一张入库待复核图片，记录来源、路径、分类与头部检测状态；"
        "图片级审批状态（approved / pending_review）由 prepared_at、n_heads 与 head_crop 派生，不落库",
        _IMAGE_COLUMNS,
    ),
    "image_role": (
        "table",
        "图片-角色关联表：图片级粗标注，一张图可关联多个角色，"
        "来源含迁移标注、人工复核、模型预测",
        {
            "image_id": "图片ID，关联 image.id（删除图片时级联删除）",
            "role_id": "角色ID；0 / 202 等占位ID表示「未命名」即无角色",
            "role_name": "角色名称（冗余存储，便于直接查询）",
            "source": "标注来源：label_migrated=原标注迁移 | human_review=人工审批 | model_predicted=模型预测",
        },
    ),
    "head_crop": (
        "table",
        "头部裁图表：训练数据核心表，每个被检出或人工框选的头部一行；"
        "删除框选为软删除，行与裁图保留",
        {
            "id": "裁图ID，自增主键",
            "image_id": "所属图片ID，关联 image.id（删除图片时级联删除）",
            "head_index": "自动检测序号（从 0 起）；手动框选为 NULL",
            "bbox_x": "框左上角 X，归一化到 0~1",
            "bbox_y": "框左上角 Y，归一化到 0~1",
            "bbox_w": "框宽度，归一化到 0~1",
            "bbox_h": "框高度，归一化到 0~1",
            "crop_path": "裁图文件名，位于 data/images/crops/ 下",
            "detector": "框来源：auto=自动检测 | manual=人工框选",
            "area_ratio": "框面积占原图面积的比例（0~1）",
            "review_status": "审核状态：pending=待审 | accepted=已确认 | deleted=已删除（软删除）",
            "assigned_role_id": "人工确认的角色ID",
            "assigned_role_name": "人工确认的角色名",
            "confidence": "人工标注置信度：high / medium / low",
            "pred_top1_role_id": "模型预测 Top-1 角色ID",
            "pred_top1_similarity": "模型预测 Top-1 相似度",
            "note": "备注",
            "reviewed_at": "审核完成时间（UTC ISO8601）",
            "created_at": "创建时间（UTC ISO8601）",
            "candidates_json": "Top-5 候选缓存（JSON 数组：role_id / role_name / "
                               "similarity_percent / confidence_percent / score_raw / "
                               "matched_image / tie_count）",
            "non_training": "是否仅图片信息标注：1=不用于角色识别训练 | 0=用于训练",
        },
    ),
    "review_progress": (
        "table",
        "复核进度表：记录复核断点（最后停留的图片/裁图），用于续审；当前未启用，表为空",
        {
            "id": "进度记录ID，自增主键",
            "image_id": "最后停留的图片ID，关联 image.id（无外键约束）",
            "last_crop_id": "最后停留的裁图ID，关联 head_crop.id",
            "updated_at": "最后更新时间（UTC ISO8601）",
        },
    ),
    "audit_log": (
        "table",
        "审批审计日志：记录人工审核与数据变更动作，用于追溯",
        {
            "id": "日志ID，自增主键",
            "action": "动作类型：review_commit / review_confirm / review_delete_box / "
                      "image_flags / image_reset / manual_box / head_non_training / "
                      "merge_alias_role 等",
            "detail": "动作详情（文本或 JSON）",
            "created_at": "动作发生时间（UTC ISO8601）",
        },
    ),
    "role": (
        "table",
        "角色表：上游 1999 角色库的本地快照，由 scripts/sync_upstream.py 同步；"
        "运行时只读本表，上游离线也能使用",
        {
            "id": "角色ID（沿用上游 ID）",
            "name": "角色名称",
            "camp": "阵营",
            "race": "种族",
            "tags": "别名 / 标签",
            "status": "上游状态：1/2=正常 | 4=占位（未命名） | 0=已弃用",
            "created_time": "上游创建时间",
            "updated_time": "上游更新时间",
            "synced_at": "最近同步时间（UTC ISO8601）",
        },
    ),
    "schema_comment": (
        "table",
        "数据字典表：存放本库所有表/视图及字段的中文说明"
        "（SQLite 无原生注释元数据，用本表在 Navicat 等工具中直接查看）",
        {
            "id": "主键ID，自增",
            "object_type": "对象类型：table=表 | view=视图",
            "object_name": "表名或视图名",
            "column_name": "字段名；空字符串表示对象级（表/视图）说明",
            "comment": "说明内容",
        },
    ),
    "v_seed_images": (
        "view",
        "视图：origin='seed' 的图片（照搬的已有数据），字段含义同 image 表",
        _IMAGE_COLUMNS,
    ),
    "v_new_images": (
        "view",
        "视图：origin='new' 的图片（审批新增），字段含义同 image 表",
        _IMAGE_COLUMNS,
    ),
}


def iter_comment_rows() -> Iterator[tuple[str, str, str, str]]:
    """展开为 schema_comment 行：先对象级说明（column_name=''），再按 DDL 字段顺序。"""
    for name, (obj_type, obj_comment, columns) in COMMENTS.items():
        yield obj_type, name, "", obj_comment
        for col, text in columns.items():
            yield obj_type, name, col, text
