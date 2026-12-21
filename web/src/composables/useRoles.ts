import { ref } from "vue"

import { reviewApi } from "@/api/endpoints"
import { errorMessage } from "@/api/client"
import type { Role } from "@/types/api"

/** 全部角色列表 + 后端搜索（/api/roles?q=）。 */
export function useRolesState() {
  const roles = ref<Role[]>([])
  const rolesError = ref("")

  async function loadRoles(q = ""): Promise<void> {
    try {
      const r = await reviewApi.roles(q)
      roles.value = r.roles
      rolesError.value = ""
    } catch (e) {
      rolesError.value = `角色加载失败：${errorMessage(e)}`
    }
  }

  return { roles, rolesError, loadRoles }
}
