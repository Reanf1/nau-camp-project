import { get } from './client'
import type { TimeInfo } from '../types'

/** 调用后端 GET /api/v1/time，返回服务器当前时间 */
export function fetchCurrentTime(): Promise<TimeInfo> {
  return get<TimeInfo>('/v1/time')
}
