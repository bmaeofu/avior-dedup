// Shared fetch/WebSocket helpers used by every module composable.
//
// One implementation of error extraction, JSON reading and run streaming so
// the modules cannot drift apart (they were three identical copies).

import { i18n } from '../i18n'

export function errorMessage(data: unknown, status: number): string {
  if (data && typeof data === 'object') {
    if ('detail' in data && typeof data.detail === 'string') return data.detail
    // FastAPI lists every invalid field of a request
    if ('detail' in data && Array.isArray(data.detail)) {
      const fields = data.detail
        .filter((entry) => typeof entry?.msg === 'string')
        .map(({ loc, msg }) => {
          const place = Array.isArray(loc) ? loc.slice(1).join('.') : ''
          return place ? `${place}: ${msg}` : msg
        })
      if (fields.length > 0) return fields.join('; ')
    }
    if ('error' in data && typeof data.error === 'string') return data.error
  }
  return `HTTP ${status}`
}

/** An HTTP error answer; `status` lets callers tell "gone" from "broken". */
export class ApiError extends Error {
  status: number

  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

export async function readJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => {
    // a login page or a cut-off answer must not pass for empty content
    if (res.ok && res.status !== 204) throw new Error(i18n.global.t('common.badAnswer'))
    return {}
  })
  if (!res.ok) {
    throw new ApiError(errorMessage(data, res.status), res.status)
  }
  return data as T
}

export function jsonBody(body: unknown): RequestInit {
  return {
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

/**
 * Stream one CLI run over its WebSocket: log lines while it runs, the final
 * status once it ends. Returns a close function.
 */
export function streamRun(
  path: string,
  onLine: (line: string) => void,
  onStatus: (state: string, error: string | null) => void,
  onReplay: () => void,
  onDisconnect: () => void,
): () => void {
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const ws = new WebSocket(`${protocol}//${location.host}${path}`)

  function detach() {
    ws.onopen = null
    ws.onmessage = null
    ws.onerror = null
    ws.onclose = null
  }

  function close() {
    detach()
    ws.close()
  }

  ws.onopen = () => onReplay()
  ws.onmessage = (event) => {
    const message = JSON.parse(event.data)
    if (message.type === 'log' && typeof message.line === 'string') {
      onLine(message.line)
    } else if (message.type === 'status') {
      if (message.state !== 'running') close()
      onStatus(message.state, message.error ?? null)
    }
  }
  ws.onerror = () => ws.close()
  ws.onclose = (event) => {
    detach()
    if (event.code === 4004) {
      onStatus('failed', i18n.global.t('run.notFound'))
    } else {
      onDisconnect()
    }
  }
  return close
}
