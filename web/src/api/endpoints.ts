import type {
  CommitRequest,
  DirectoryResponse,
  ImageFlagsBody,
  ReviewImagePayload,
  ReviewResponse,
  RolesRefreshResponse,
  RolesResponse,
  Stats,
} from "@/types/api"
import { api, postForm } from "@/api/client"

/** POST JSON（/api/review/commit 有嵌套数组，不能用 FormData）。 */
export function postJson<T>(path: string, body: unknown): Promise<T> {
  return api<T>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  })
}

export const reviewApi = {
  roles(q = ""): Promise<RolesResponse> {
    const url = q ? `/api/roles?q=${encodeURIComponent(q)}` : "/api/roles"
    return api<RolesResponse>(url)
  },

  /** 手动从上游 1999 服务同步最新角色并刷新后端缓存。 */
  refreshRoles(): Promise<RolesRefreshResponse> {
    return api<RolesRefreshResponse>("/api/roles/refresh", { method: "POST" })
  },

  stats(): Promise<Stats> {
    return api<Stats>("/api/stats")
  },

  directory(): Promise<DirectoryResponse> {
    return api<DirectoryResponse>("/api/review/directory")
  },

  next(afterImageId: number | null): Promise<ReviewResponse> {
    const url = afterImageId !== null ? `/api/review/next?after_image_id=${afterImageId}` : "/api/review/next"
    return api<ReviewResponse>(url)
  },

  prev(beforeImageId: number): Promise<ReviewResponse> {
    return api<ReviewResponse>(`/api/review/prev?before_image_id=${beforeImageId}`)
  },

  image(imageId: number): Promise<ReviewImagePayload> {
    return api<ReviewImagePayload>(`/api/review/image/${imageId}`)
  },

  /** 一次性提交整张图暂存的头部修改；全部成功或全部失败。 */
  commit(body: CommitRequest): Promise<ReviewImagePayload> {
    return postJson<ReviewImagePayload>("/api/review/commit", body)
  },

  imageFlags(body: ImageFlagsBody): Promise<ReviewImagePayload> {
    return postForm<ReviewImagePayload>("/api/review/image-flags", { ...body })
  },

  headNonTraining(cropId: number, nonTraining: boolean): Promise<ReviewImagePayload> {
    return postForm<ReviewImagePayload>("/api/review/head-non-training", {
      crop_id: cropId,
      non_training: nonTraining ? 1 : 0,
    })
  },

  reset(imageId: number): Promise<ReviewImagePayload> {
    return postForm<ReviewImagePayload>("/api/review/reset", { image_id: imageId })
  },
}
