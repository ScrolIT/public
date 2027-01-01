import { useAuthStore } from '@/stores/authStore'

/**
 * 백엔드 API 호출의 공통 처리. 명세: docs/api-spec.md
 *
 * 개발 중에는 Vite 프록시가 /api 를 백엔드로 넘긴다(vite.config.ts).
 * 백엔드에 CORS 설정이 없으므로 다른 오리진을 직접 부르지 않는다.
 */
const BASE_URL = import.meta.env.VITE_API_BASE_URL ?? '/api/v1'

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.status = status
    this.code = code
  }
}

type Query = Record<string, string | number | null | undefined>

interface RequestOptions {
  method?: 'GET' | 'POST' | 'PATCH' | 'DELETE'
  query?: Query
  body?: unknown
  /** 페이지를 떠나는 중에도 요청을 끝까지 보낸다 (체류 시간 기록용) */
  keepalive?: boolean
}

let onUnauthorized: () => void = () => {}

/** 토큰이 만료되거나 거부됐을 때 할 일 (세션 정리). App 에서 등록한다 */
export function setUnauthorizedHandler(handler: () => void) {
  onUnauthorized = handler
}

function buildUrl(path: string, query?: Query): string {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value !== null && value !== undefined && value !== '') params.set(key, String(value))
  }
  const qs = params.toString()
  return `${BASE_URL}${path}${qs ? `?${qs}` : ''}`
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = 'GET', query, body, keepalive } = options
  const headers: Record<string, string> = { Accept: 'application/json' }
  if (body !== undefined) headers['Content-Type'] = 'application/json'
  const token = useAuthStore.getState().token
  if (token) headers.Authorization = `Bearer ${token}`

  let res: Response
  try {
    res = await fetch(buildUrl(path, query), {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      keepalive,
    })
  } catch {
    throw new ApiError(0, 'NETWORK_ERROR', '서버에 연결할 수 없어요. 잠시 후 다시 시도해 주세요.')
  }

  if (res.status === 401 && token) onUnauthorized()

  if (!res.ok) {
    // 에러 포맷: { "error": { "code": ..., "message": ... } }
    const payload = (await res.json().catch(() => null)) as { error?: { code?: string; message?: string } } | null
    throw new ApiError(
      res.status,
      payload?.error?.code ?? `HTTP_${res.status}`,
      payload?.error?.message ?? '요청을 처리하지 못했어요.',
    )
  }

  if (res.status === 204) return undefined as T
  const text = await res.text()
  return (text ? JSON.parse(text) : undefined) as T
}

/** 사용자에게 보여줄 에러 문구 */
export function errorMessage(error: unknown): string {
  return error instanceof ApiError ? error.message : '알 수 없는 오류가 발생했어요.'
}
