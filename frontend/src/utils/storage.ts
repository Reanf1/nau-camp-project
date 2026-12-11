// 隐私模式下连读取 sessionStorage 属性也可能失败，保留当前页面的内存状态。
export function safeSessionGet(key: string) {
  try { return sessionStorage.getItem(key) } catch { return null }
}
export function safeSessionSet(key: string, value: string) {
  try { sessionStorage.setItem(key, value); return true } catch { return false }
}
export function safeSessionRemove(key: string) {
  try { sessionStorage.removeItem(key) } catch { /* 浏览器禁用了存储。 */ }
}
export function safeSessionJson<T>(key: string, valid: (value: unknown) => value is T): T | null {
  const raw = safeSessionGet(key)
  if (raw === null) return null
  try {
    const value: unknown = JSON.parse(raw)
    if (valid(value)) return value
  } catch { /* 无法解析或旧格式不兼容时，只清理这条记录。 */ }
  safeSessionRemove(key)
  return null
}
