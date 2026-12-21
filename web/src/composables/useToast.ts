import { ref } from "vue"

const message = ref("")
const kind = ref("")
let timer: ReturnType<typeof setTimeout> | undefined

/** 全局 toast：同一时刻只显示一条，2.2s 后自动隐藏（对齐旧 app.js）。 */
export function useToast() {
  function show(msg: string, k = ""): void {
    message.value = msg
    kind.value = k
    clearTimeout(timer)
    timer = setTimeout(() => {
      message.value = ""
    }, 2200)
  }

  return { message, kind, show }
}
