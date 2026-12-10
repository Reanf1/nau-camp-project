import type { Router } from 'vue-router'

// 详情页可能从其他工作台进入，直接打开链接时才回到所属列表。
export function goBack(router: Router, fallback: string) {
  if (window.history.state?.back) router.back()
  else void router.push(fallback)
}

export function scrollToTop() {
  globalThis.window?.scrollTo?.({ top: 0, behavior: 'smooth' })
}
