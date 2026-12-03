// 局域网 HTTP 页面也可用 getRandomValues 生成相同格式的第四版 UUID。
export function newRequestId(): string {
  if (typeof crypto.randomUUID === 'function') return crypto.randomUUID()
  const bytes = crypto.getRandomValues(new Uint8Array(16))
  bytes[6] = (bytes[6] & 15) | 64
  bytes[8] = (bytes[8] & 63) | 128
  const hex = Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('')
  return [hex.slice(0, 8), hex.slice(8, 12), hex.slice(12, 16), hex.slice(16, 20), hex.slice(20)].join('-')
}

// 同一提交失败后沿用编号。参数或上游版本变化后，生成新的编号。
export function requestNumber() {
  let previous: string | undefined, id = ''
  return (body: unknown) => {
    const signature = JSON.stringify(body)
    if (signature !== previous) { previous = signature; id = newRequestId() }
    return id
  }
}
