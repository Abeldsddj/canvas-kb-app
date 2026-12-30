import { MOCK } from './mode'
import type { ErrorResponse } from './types'

export class ApiError extends Error {
  readonly status: number
  readonly code: string

  constructor(status: number, code: string, message: string) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
  }
}

export interface ApiRequest {
  method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE'
  path: string
  body?: unknown
  form?: FormData
  signal?: AbortSignal
}

function isErrorResponse(value: unknown): value is ErrorResponse {
  const error = (value as ErrorResponse | null)?.error
  return typeof error?.code === 'string' && typeof error.message === 'string'
}

async function send(req: ApiRequest): Promise<Response> {
  if (MOCK) {
    const { handleMock } = await import('../mocks/server')
    return handleMock(req)
  }
  try {
    return await fetch(req.path, {
      method: req.method,
      signal: req.signal,
      headers: req.body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: req.form ?? (req.body === undefined ? undefined : JSON.stringify(req.body)),
    })
  } catch (cause) {
    if (req.signal?.aborted) throw cause
    throw new ApiError(0, 'network', '连不上本机服务，请确认 Canvas-KB 仍在运行')
  }
}

async function checked(req: ApiRequest): Promise<Response> {
  const response = await send(req)
  if (response.ok) return response
  const payload: unknown = await response.json().catch(() => null)
  if (isErrorResponse(payload)) {
    throw new ApiError(response.status, payload.error.code, payload.error.message)
  }
  // 开发代理连不上后端时返回空的 5xx，不是后端自己的错误格式。
  throw new ApiError(
    response.status,
    'http_error',
    response.status >= 500
      ? '本机服务没有正常响应，请确认 Canvas-KB 仍在运行'
      : `请求失败（${response.status}）`,
  )
}

export async function requestJson<T>(req: ApiRequest): Promise<T> {
  return (await checked(req)).json() as Promise<T>
}

export function errorMessage(error: unknown): string {
  return error instanceof Error && error.message ? error.message : '出了点问题，请重试'
}
