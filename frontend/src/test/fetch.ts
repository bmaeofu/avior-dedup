import { vi } from 'vitest'

export interface Call { method: string; url: string; body: unknown }
type Answer = unknown | ((call: Call) => unknown)

/**
 * Replace fetch. Keys are `METHOD url`; a value (or function result) that is a
 * number becomes that HTTP status, anything else a JSON answer. Unknown
 * requests answer 404.
 */
export function mockFetch(answers: Record<string, Answer>) {
  const calls: Call[] = []
  vi.stubGlobal('fetch', async (url: string, init: RequestInit = {}) => {
    const call = {
      method: init.method ?? 'GET',
      url,
      body: typeof init.body === 'string' ? JSON.parse(init.body) : undefined,
    }
    calls.push(call)
    const answer = answers[`${call.method} ${url}`]
    const value = typeof answer === 'function' ? await answer(call) : answer
    if (value instanceof Response) return value
    if (value === undefined) return new Response('{}', { status: 404 })
    if (typeof value === 'number') {
      return new Response(value === 204 ? null : '{}', { status: value })
    }
    return new Response(JSON.stringify(value), { status: 200 })
  })
  return { answers, calls, sent: (method: string) => calls.filter((call) => call.method === method) }
}
