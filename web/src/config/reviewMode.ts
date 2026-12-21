/**
 * 运行时「快速审批」开关（保存在 localStorage，默认关闭）。
 *
 * 开启后：
 *  - 点「完成审批」时，有模型推荐（predicted_role）的待审头按推荐确认，
 *    无推荐的已有头按「删除框选」软删除，未确认的新添加框直接丢弃
 *  - 跳过所有 window.confirm / beforeunload 确认弹窗
 *
 * 关闭后（默认）：必须逐个确认或删除所有头，「完成审批」才可点击；
 * 离开/重置/刷新时的确认弹窗照常询问。
 */
const STORAGE_KEY = "re1999-review-fast-mode"

export function readFastMode(): boolean {
  try {
    return typeof localStorage !== "undefined" && localStorage.getItem(STORAGE_KEY) === "1"
  } catch {
    return false
  }
}

export function writeFastMode(v: boolean): void {
  try {
    if (typeof localStorage !== "undefined") localStorage.setItem(STORAGE_KEY, v ? "1" : "0")
  } catch {
    /* localStorage 不可用时仅本次会话生效 */
  }
}
