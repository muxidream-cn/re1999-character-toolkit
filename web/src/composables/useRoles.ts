import { ref } from "vue"

import { reviewApi } from "@/api/endpoints"
import { errorMessage } from "@/api/client"
import type { Role } from "@/types/api"

/** 全部角色列表 + 后端搜索（/api/roles?q=）+ 手动从上游刷新角色。 */
export function useRolesState() {
  const roles = ref<Role[]>([])
  const rolesError = ref("")
  const refreshing = ref(false)

  async function loadRoles(q = ""): Promise<void> {
    try {
      const r = await reviewApi.roles(q)
      roles.value = r.roles
      rolesError.value = ""
    } catch (e) {
      rolesError.value = `角色加载失败：${errorMessage(e)}`
    }
  }

  /** 手动从上游 1999 服务同步最新角色；完成后按当前搜索词重新加载列表。 */
  async function refreshRoles(q = ""): Promise<{ ok: boolean; message: string }> {
    if (refreshing.value) return { ok: false, message: "正在刷新角色…" }
    refreshing.value = true
    try {
      const r = await reviewApi.refreshRoles()
      await loadRoles(q)
      return { ok: true, message: `角色已更新（共 ${r.total} 个）` }
    } catch (e) {
      return { ok: false, message: `角色刷新失败：${errorMessage(e)}` }
    } finally {
      refreshing.value = false
    }
  }

  return { roles, rolesError, refreshing, loadRoles, refreshRoles }
}
