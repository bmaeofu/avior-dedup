import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp } from 'vue'
import { setLocale } from '../i18n'
import type { JobRequest } from '../types'
import { useJob } from './useJob'

class FakeWebSocket {
  static all: FakeWebSocket[] = []
  onopen: (() => void) | null = null
  onmessage: ((event: { data: string }) => void) | null = null
  onerror: (() => void) | null = null
  onclose: (() => void) | null = null
  constructor() { FakeWebSocket.all.push(this) }
  close() { this.onclose?.() }
  send(message: unknown) { this.onmessage?.({ data: JSON.stringify(message) }) }
  drop() { this.onerror?.(); this.onclose?.() }
}

const KEY = 'avior-dedup-job-id'
const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>()
const flush = () => vi.advanceTimersByTimeAsync(0)
const second = () => vi.advanceTimersByTimeAsync(1000)
let unmount: () => void

function mountJob() {
  let job!: ReturnType<typeof useJob>
  const app = createApp({ setup() { job = useJob(); return () => null } })
  app.mount(document.createElement('div'))
  unmount = () => { app.unmount(); unmount = () => {} }
  return job
}

/** A started job that reports progress over its first socket. */
async function runningJob() {
  const job = mountJob()
  fetchMock.mockResolvedValueOnce(reply({ job_id: '1' }, 201))
  await job.startJob({} as JobRequest)
  FakeWebSocket.all[0].onopen?.()
  FakeWebSocket.all[0].send({ phase: 'scanning' })
  fetchMock.mockClear()
  return job
}

beforeEach(() => {
  setLocale('de')
  vi.useFakeTimers()
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('WebSocket', FakeWebSocket)
  fetchMock.mockReset()
  FakeWebSocket.all = []
  sessionStorage.clear()
})
afterEach(() => {
  unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('keeps a dropped job running and reconnects', async () => {
  const job = await runningJob()
  FakeWebSocket.all[0].drop()
  expect(job.state.value).toBe('scanning')
  expect(job.reconnecting.value).toBe(true)

  fetchMock.mockResolvedValueOnce(reply({ state: 'running' }))
  await second()
  expect(fetchMock).toHaveBeenCalledWith('/api/jobs/1')
  expect(FakeWebSocket.all).toHaveLength(2)
  expect(job.isRunning.value).toBe(true)
  FakeWebSocket.all[1].onopen?.()
  expect(job.reconnecting.value).toBe(false)
})

it('shows the result of a job that finished in the meantime', async () => {
  const job = await runningJob()
  FakeWebSocket.all[0].drop()
  fetchMock.mockResolvedValueOnce(reply({ state: 'completed', result: { groups_found: 3 } }))
  await second()
  expect(job.state.value).toBe('completed')
  expect(job.result.value).toEqual({ groups_found: 3 })
  expect(job.reconnecting.value).toBe(false)
  expect(FakeWebSocket.all).toHaveLength(1)
  expect(sessionStorage.getItem(KEY)).toBeNull()
})

it('reports a job the server no longer knows', async () => {
  const job = await runningJob()
  FakeWebSocket.all[0].drop()
  fetchMock.mockResolvedValueOnce(reply({ detail: 'Job not found' }, 404))
  await second()
  expect(job.state.value).toBe('failed')
  expect(job.error.value).toContain('Der Job ist auf dem Server nicht mehr bekannt.')
  expect(sessionStorage.getItem(KEY)).toBeNull()
})

it('keeps trying while the server is unreachable or answers 5xx', async () => {
  const job = await runningJob()
  FakeWebSocket.all[0].drop()
  fetchMock
    .mockRejectedValueOnce(new TypeError('Failed to fetch'))
    .mockResolvedValueOnce(reply({}, 502))
    .mockResolvedValueOnce(reply({ state: 'running' }))
  await second()
  expect(fetchMock).toHaveBeenCalledTimes(1)
  await second()
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect(job.isRunning.value).toBe(true)
  await second()
  expect(fetchMock).toHaveBeenCalledTimes(3)
  expect(FakeWebSocket.all).toHaveLength(2)
})

it('discards a status answer that arrives after a reset', async () => {
  const job = await runningJob()
  FakeWebSocket.all[0].drop()
  let answer!: (res: Response) => void
  fetchMock.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
  await second()
  job.reset()
  answer(reply({ state: 'completed', result: {} }))
  await flush()
  expect(job.state.value).toBe('idle')
  expect(job.result.value).toBeNull()
})

it('keeps the remembered job when the server is briefly down on page load', async () => {
  sessionStorage.setItem(KEY, '1')
  fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  const job = mountJob()
  await flush()
  expect(sessionStorage.getItem(KEY)).toBe('1')
  expect(job.reconnecting.value).toBe(true)

  fetchMock.mockResolvedValueOnce(reply({ state: 'running' }))
  await second()
  expect(job.isRunning.value).toBe(true)
  expect(FakeWebSocket.all).toHaveLength(1)
})

it('says so when the server no longer knows the remembered job', async () => {
  sessionStorage.setItem(KEY, '1')
  fetchMock.mockResolvedValueOnce(reply({}, 404))
  const job = mountJob()
  await flush()
  expect(job.state.value).toBe('failed')
  expect(job.error.value).toContain('nicht mehr bekannt')
  expect(sessionStorage.getItem(KEY)).toBeNull()
})

it('reports a cancel request that did not reach the server', async () => {
  const job = await runningJob()
  fetchMock.mockRejectedValueOnce(new TypeError('Failed to fetch'))
  await job.cancelJob()
  expect(job.cancelFailed.value).toBe(true)
  fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
  await job.cancelJob()
  expect(job.cancelFailed.value).toBe(false)
})

it('stops polling after unmount', async () => {
  await runningJob()
  FakeWebSocket.all[0].drop()
  unmount()
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetchMock).not.toHaveBeenCalled()
})

it('remembers a job that starts while the page is being left, without following it', async () => {
  const job = mountJob()
  let answer!: (res: Response) => void
  fetchMock.mockReturnValueOnce(new Promise((resolve) => { answer = resolve }))
  const started = job.startJob({} as JobRequest)
  unmount()
  answer(reply({ job_id: '7' }, 201))
  await started
  expect(sessionStorage.getItem(KEY)).toBe('7')
  expect(FakeWebSocket.all).toHaveLength(0)
})
