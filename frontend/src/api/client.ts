import axios, { type AxiosRequestConfig } from 'axios'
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
  // 导出接口的错误包也会被 Axios 包装为 Blob，先还原才能显示业务码和排查编号。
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
  if (body.code !== 0) throw envelopeError(response.status, body, '接口响应异常')
  return body.data
}

export function get<T>(url: string): Promise<T> {
  return request<T>({ url })
}

export async function download(url: string, format: string): Promise<Blob> {
  const response = await http.get<Blob>(url, { params: { format }, responseType: 'blob' })
  return response.data
}

export function errorText(cause: unknown): string {
  if (cause instanceof ApiError) {
    return [cause.message, cause.code && String(cause.code), cause.traceId && '排查编号 ' + cause.traceId].filter(Boolean).join(' · ')
  }
  return cause instanceof Error ? cause.message : '请求失败，请重试'
}
