import axios, { type AxiosRequestConfig } from 'axios'
import { userErrorText } from '../utils/errorText'
import type { ApiResponse } from '../types'

const http = axios.create({ baseURL: '/api', timeout: 15_000 })

export class ApiError extends Error {
  constructor(
    public readonly httpStatus: number,
    public readonly code: number,
    message: string,
    public readonly data: unknown = null,
    public readonly traceId: string | null = null,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

function envelopeError(status: number, body: Partial<ApiResponse<unknown>>, message: string, trace?: string) {
  return new ApiError(status, body.code ?? 0, body.message || message, body.data ?? null, body.trace_id ?? trace ?? null)
}

http.interceptors.response.use(response => response, async (cause: unknown) => {
  if (!axios.isAxiosError(cause)) throw cause
  const response = cause.response
  let body = response?.data
  // 导出接口的错误包也会被 Axios 包装为 Blob，先还原才能按出错原因给出提示。
  if (body instanceof Blob) {
    try { body = JSON.parse(await body.text()) } catch { body = null }
  }
  const message = response ? cause.message : cause.code === 'ECONNABORTED'
    ? '请求超时，请重新载入检查处理结果' : '无法连接服务，请检查网络后重试'
  throw envelopeError(response?.status ?? 0, body ?? {}, message, response?.headers['x-trace-id'])
})

export async function request<T>(config: AxiosRequestConfig): Promise<T> {
  const response = await http.request<ApiResponse<T>>(config)
  const body = response.data
  if (body.code !== 0) throw envelopeError(response.status, body, '操作未完成，请稍后重试')
  return body.data
}

export function get<T>(url: string): Promise<T> {
  return request<T>({ url })
}

// 朗读成功返回二进制；部分网关会以成功状态转发 JSON 错误包。
export async function postAudio(url: string, data: unknown) {
  const response = await http.post<Blob>(url, data, { responseType: 'blob', timeout: 120_000 })
  const mime = String(response.headers['content-type'] || response.data.type || '').split(';')[0].trim().toLowerCase()
  if (mime === 'audio/wav' || mime === 'audio/mpeg') return response.data.slice(0, response.data.size, mime)
  if (mime.includes('json')) {
    const body = JSON.parse(await response.data.text())
    throw envelopeError(response.status, body, '朗读失败，请重试')
  }
  throw new Error('没有收到可播放的音频，请重试。')
}

export async function download(url: string, format: string) {
  const response = await http.get<Blob>(url, { params: { format }, responseType: 'blob' })
  return { blob: response.data, disposition: String(response.headers['content-disposition'] ?? '') }
}

export function projectNameErrorText(cause: unknown) {
  return cause instanceof ApiError && cause.code === 40905
    ? '已有同名项目，请修改名称或归入已有项目。' : errorText(cause)
}

export function errorText(cause: unknown): string {
  return userErrorText(cause instanceof Error ? cause.message : '', cause instanceof ApiError ? cause.code : 0)
}
