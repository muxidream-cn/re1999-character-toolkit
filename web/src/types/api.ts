/** 后端 API 数据契约（对齐 src/api/review.py、src/api/__init__.py、src/db/__init__.py）。 */

export type Bbox = [number, number, number, number]

export interface BoxRect {
  x: number
  y: number
  w: number
  h: number
}

export type ReviewStatus = "pending" | "accepted" | "deleted"

export interface Candidate {
  role_id: number
  role_name: string
  similarity_percent: number
  confidence_percent?: number
  score_raw: number
  matched_image: string
  /** 该分数档上的参考图数量；>1 说明可能与其他角色共享标注 */
  tie_count: number
}

export interface PredictedRole {
  role_id: number
  role_name: string
}

export interface Role {
  id: number
  name: string
  camp: string
  race: string
}

export interface Head {
  crop_id: number
  head_index: number | null
  detector: string
  bbox: Bbox
  area_ratio: number
  review_status: ReviewStatus
  assigned_role_id: number | null
  assigned_role_name: string | null
  predicted_role: PredictedRole | null
  note: string | null
  confidence: number | null
  /** true=只作图片信息标注，不用于角色识别训练 */
  non_training: boolean
  crop_url: string
  candidates: Candidate[]
  /** 前端暂存的新框（尚未提交到后端）：crop_id 为负数临时 id */
  is_new?: boolean
  client_id?: string
}

/** 已有头的暂存覆盖层（只保存与服务端不同的字段）。 */
export interface HeadEdit {
  status?: "accepted" | "deleted"
  role?: DraftRole | null
  bbox?: BoxRect
  note?: string | null
  non_training?: boolean
}

/** 前端暂存的新添加框（提交前不出现在服务端）。 */
export interface NewHeadDraft {
  tempId: number
  clientId: string
  bbox: BoxRect
  status: "pending" | "accepted"
  role: DraftRole | null
  note: string | null
  non_training: boolean
}

/** POST /api/review/commit 的单条操作。 */
export interface CommitHead {
  crop_id?: number
  client_id?: string
  status: "accepted" | "deleted"
  role_id?: number
  role_name?: string
  note?: string | null
  non_training?: boolean
  bbox?: Bbox
}

export interface CommitRequest {
  image_id: number
  heads: CommitHead[]
}

export interface DeclaredRole {
  role_id: number
  role_name: string
}

export interface Stats {
  images_total: number
  images_seed: number
  images_new: number
  image_roles: number
  images_approved: number
  images_pending_review: number
  images_deferred: number
  images_flagged: number
  images_unprepared: number
  images_failed: number
  images_with_crops: number
  pending_by_source: Record<string, number>
  pending_by_category: Record<string, number>
  crops_total: number
  crops_pending: number
  crops_accepted: number
  crops_deleted: number
  roles_with_crops: number
  /** 仅 /api/stats 返回 */
  per_role?: { role_id: number | null; role_name: string | null; n: number }[]
}

/** /api/review/next、/api/review/prev 在无图可审时返回。 */
export interface DonePayload {
  done: true
  message?: string
  stats?: Stats
}

/** 后端 build_payload 的错误分支（/api/review/next、/api/review/prev 会直接返回）。 */
export interface ReviewErrorPayload {
  done?: undefined
  error: string
  image_id?: number
  file_name?: string
  stats?: Stats
}

/** 后端 build_payload 的正常分支。 */
export interface ReviewImagePayload {
  done?: false
  error?: undefined
  image_id: number
  image_url: string
  file_name: string
  source: string
  category: string | null
  width: number | null
  height: number | null
  n_heads: number
  prepared: boolean
  approved: boolean
  deferred: boolean
  flagged: boolean
  heads: Head[]
  declared_roles: DeclaredRole[]
  stats?: Stats
  /** 现有后端未返回，保留给兼容展示（读取失败徽章） */
  failed?: boolean
  new_crop_id?: number
}

export type ReviewResponse = DonePayload | ReviewErrorPayload | ReviewImagePayload

/** 区分正常整图 payload 与错误分支（done 已先行排除）。 */
export function isReviewImagePayload(d: ReviewImagePayload | ReviewErrorPayload): d is ReviewImagePayload {
  return "image_url" in d
}

export interface DirectoryItem {
  id: number
  file_name: string
  source: string
  category: string | null
  prepared: boolean
  failed: boolean
  approved: boolean
  pending_review: boolean
  deferred: boolean
  flagged: boolean
  n_heads: number | null
  n_crops: number
  n_pending: number
  n_accepted: number
  n_deleted: number
}

export interface DirectoryResponse {
  total: number
  items: DirectoryItem[]
  stats: Stats
}

export interface RolesResponse {
  total: number
  roles: Role[]
}

/** POST /api/roles/refresh 的返回：从上游同步后的角色数量。 */
export interface RolesRefreshResponse {
  ok: boolean
  upstream: number
  valid: number
  total: number
}

export interface DraftRole {
  role_id: number
  role_name: string
}

export interface ConfirmBody {
  crop_id: number
  role_id: number
  role_name: string
  note?: string | null
  bbox_x?: number
  bbox_y?: number
  bbox_w?: number
  bbox_h?: number
}

export interface ImageFlagsBody {
  image_id: number
  deferred?: number
  flagged?: number
}

export interface ManualBoxBody {
  image_id: number
  bbox_x: number
  bbox_y: number
  bbox_w: number
  bbox_h: number
  note?: string | null
}

export type FormValue = string | number | boolean | null | undefined
