/** 打分可视化接口类型（对应 src/api/scoring.py）。 */

export interface ScoreModel {
  judge_source: string
  n_vectors: number
  dim: number
  n_roles: number
  threshold: number
  threshold_note: string
  score_type: string
  built_at: string | null
  encoder: string | null
  best_model: string
  flagged_crops: number
  cv: Record<string, { n: number; top1: number; top3: number; margin: number }>
  train_source: string | null
  note: string
  threshold_pct: number
}

export interface ScoreSample {
  crop_id: number
  image_id: number
  role_id: number
  role_name: string
  crop_path: string
  image_name: string
  thumb_url: string
  crop_url: string
  cos: number
  diff: number
  similarity_percent: number
  confidence_percent: number
  passed: boolean
  rank?: number
}

export interface ScoreCandidate {
  rank: number
  role_id: number
  role_name: string
  diff: number
  score_raw: number
  cos: number
  similarity_percent: number
  confidence_percent: number
  passed: boolean
  margin_to_threshold: number
  matched: ScoreSample
  evidence: ScoreSample[]
}

export interface CropScore {
  crop_id: number
  in_train: boolean
  exclude_self: boolean
  vector: { dim: number; norm: number; model: string }
  stats: {
    max_cos: number
    mean_cos: number
    n_compared: number
    n_excluded_self: number
  }
  threshold: number
  candidates: ScoreCandidate[]
  neighbors: ScoreSample[]
}

export interface ScoredHead {
  crop_id: number
  head_index: number | null
  detector: string
  bbox: [number, number, number, number]
  review_status: "pending" | "accepted" | "deleted"
  assigned_role_id: number | null
  assigned_role_name: string | null
  confidence: string | null
  non_training: boolean
  note: string | null
  crop_path: string
  crop_url: string
  thumb_url: string
  in_train: boolean
  selected: boolean
  score?: CropScore
  score_error?: string
}

export interface ImageScoreResponse {
  model: ScoreModel
  image: {
    image_id: number
    file_name: string
    source: string
    category: string
    width: number | null
    height: number | null
    approved: boolean
    flagged: boolean
    deferred: boolean
    image_url: string
  }
  declared_roles: { role_id: number; role_name: string }[]
  reviewed_roles: { role_id: number; role_name: string }[]
  heads: ScoredHead[]
  selected_crop_id: number | null
}

export interface OverviewMetric {
  n: number
  n_roles: number
  top1: number
  top3: number
  margin_mean: number
  diff_median: number
  diff_mean: number
  passed_rate: number
  passed_precision: number
  passed_coverage_of_correct: number
  threshold: number
}

export interface OverviewExample {
  crop_id: number
  image_id: number
  image_name: string
  crop_path: string
  thumb_url: string
  crop_url: string
  true_role_id: number
  true_role_name: string
  pred_role_id: number
  pred_role_name: string
  diff: number
  confidence_percent: number
  correct: boolean
  top3_accurate: boolean
  passed: boolean
  top3: { role_id: number; role_name: string; diff: number; passed: boolean }[]
}

export interface OverviewResponse {
  model: ScoreModel
  metrics: OverviewMetric
  histogram: { lo: number; hi: number; correct: number; wrong: number }[]
  confusion: {
    true_role_id: number
    true_role_name: string
    pred_role_id: number
    pred_role_name: string
    count: number
  }[]
  worst_roles: {
    role_id: number
    role_name: string
    n: number
    top1: number
    n_wrong: number
  }[]
  examples: OverviewExample[]
  cache: { dir: string; files: number; bytes: number }
}
