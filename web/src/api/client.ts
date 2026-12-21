/** 与旧 app.js 一致的 fetch 封装：非 2xx 时读取 detail 并截断到 200 字符。 */

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
  }
}

export async function api<T>(path: string, opts?: RequestInit): Promise<T> {
  const res = await fetch(path, opts)
  if (!res.ok) {
    let txt = ""
    try {
      const j = (await res.clone().json()) as { detail?: unknown }
      txt = typeof j.detail === "string" ? j.detail : JSON.stringify(j.detail ?? "")
    } catch {
      txt = await res.text().catch(() => "")
    }
    throw new ApiError(res.status, `${res.status} ${txt.slice(0, 200)}`)
  }
  return res.json() as Promise<T>
}

export function toForm(obj: Record<string, string | number | boolean | null | undefined>): FormData {
  const fd = new FormData()
  for (const [k, v] of Object.entries(obj)) {
    if (v !== null && v !== undefined) fd.append(k, String(v))
  }
  return fd
}

export function postForm<T>(
  path: string,
  obj: Record<string, string | number | boolean | null | undefined>,
): Promise<T> {
  return api<T>(path, { method: "POST", body: toForm(obj) })
}

/** 把未知异常转成可展示文本（与旧实现的 e.message 一致）。 */
export function errorMessage(e: unknown): string {
  return e instanceof Error ? e.message : String(e)
}
