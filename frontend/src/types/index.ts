export interface ApiResponse<T> {
  code: number
  message: string
  data: T
  trace_id: string | null
}

/** GET /api/v1/time 的 data 结构 */
export interface TimeInfo {
  /** 带时区偏移的 ISO 8601 字符串 */
  iso: string
  /** yyyy-MM-dd */
  date: string
  /** HH:mm:ss */
  time: string
  /** Unix 秒级时间戳 */
  timestamp: number
  /** UTC 偏移，如 +08:00 */
  timezone: string
}
