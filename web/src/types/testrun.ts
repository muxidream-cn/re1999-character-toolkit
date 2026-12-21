/** 识别测试接口类型（对应 src/api/testrun.py）。 */

export interface TestCandidate {
  role_id: number
  role_name: string
  similarity_percent: number
  confidence_percent?: number | null
  score_raw: number
  matched_image: string
  matched_thumb_url?: string | null
  matched_crop_url?: string | null
  matched_crop_id?: number | null
  matched_image_id?: number | null
  tie_count: number
}

export interface TestHead {
  head_index: number
  bbox: [number, number, number, number]
  area_ratio: number
  crop_url: string | null
  candidates: TestCandidate[]
}

export interface TestModelInfo {
  judge_source: string
  n_vectors: number
  n_roles: number
  threshold: number
  score_type: string
}

export interface TestResult {
  result_id: string
  file_name: string
  image_url: string
  width: number
  height: number
  n_heads: number
  crop_mode: string
  threshold: number
  score_type: string
  heads: TestHead[]
  whole_candidates: TestCandidate[]
  elapsed_ms: number
  cached: boolean
  model: TestModelInfo
}

export interface FolderImage {
  rel_path: string
  path: string
  name: string
  size: number
}

export interface FolderScan {
  dir: string
  recursive: boolean
  total: number
  truncated: boolean
  images: FolderImage[]
}

export interface TestCacheStats {
  dir: string
  uploads: number
  crops: number
  bytes: number
  cached_results: number
}
