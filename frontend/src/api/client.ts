import axios from 'axios'

/** 后端统一响应包体 */
interface Envelope<T> {
  code: number
  message: string
  data: T
  trace_id: string | null
}

const http = axios.create({
  baseURL: '/api',
  timeout: 10_000,
})

// 统一拆包：业务代码直接拿到 data，非 0 的 code 直接抛出
http.interceptors.response.use(
  (response) => {
    const body = response.data as Envelope<unknown>
    if (body && typeof body.code === 'number' && body.code !== 0) {
      return Promise.reject(new Error(body.message || `接口返回错误码 ${body.code}`))
    }
    return (body?.data ?? body) as never
  },
  (error) => {
    const message: string =
      error?.response?.data?.message || error?.message || '网络请求失败，请确认后端已启动'
    return Promise.reject(new Error(message))
  },
)

export function get<T>(url: string): Promise<T> {
  return http.get(url) as unknown as Promise<T>
}
