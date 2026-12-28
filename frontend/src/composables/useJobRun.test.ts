import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { createApp, ref } from 'vue'
import { mockFetch } from '../test/fetch'
import { mockWebSocket, type FakeWebSocket } from '../test/websocket'
import type { JobResult, RunHistoryEntry } from '../types'
import { useJobRun } from './useJobRun'

const run = (id: number, status: string, extra: Partial<RunHistoryEntry> = {}): RunHistoryEntry => ({
  id, module: 'dedup', mode: 'f', status, params: {},
  created_at: '2026-12-28 16:53:38', finished_at: status === 'running' ? null : '2026-12-28 16:54:00',
  summary: null, ...extra,
})
const RUN = (id: number) => `GET /api/history/${id}`
const PROGRESS = { phase: 'scanning', files_scanned: 5 }
const RESULT = { files_scanned: 9, groups_found: 3, action_counts: {}, action_sizes: {}, log_path: null }
const working = {
  [RUN(4)]: { run: run(4, 'running'), job_id: 'j4' },
  'GET /api/jobs/j4': { job_id: 'j4', state: 'running', progress: PROGRESS },
}

let sockets: FakeWebSocket[]
let unmount: () => void
async function follow(id: number, module: 'dedup' | 'searchmove' = 'dedup') {
  const runId = ref(id)
  let job!: ReturnType<typeof useJobRun<JobResult>>
  const app = createApp({ setup() { job = useJobRun<JobResult>(module, runId); return () => null } })
  app.mount(document.createElement('div'))
  unmount = () => app.unmount()
  await flushPromises()
  return { job, runId }
}
const second = () => vi.advanceTimersByTimeAsync(1000)

beforeEach(() => {
  vi.useFakeTimers()
  sockets = mockWebSocket()
})
afterEach(() => {
  unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('follows a running run and takes over result and end time', async () => {
  const api = mockFetch({ ...working })
  const { job } = await follow(4)
  expect(sockets[0].url).toContain('/api/ws/jobs/j4')
  expect(job.progress.value).toEqual(PROGRESS)
  sockets[0].open()
  sockets[0].send({ ...PROGRESS, files_scanned: 8 })
  expect(job.progress.value?.files_scanned).toBe(8)

  api.answers[RUN(4)] = { run: run(4, 'completed'), job_id: 'j4' }
  sockets[0].send({ job_id: 'j4', state: 'completed', progress: null, result: RESULT, error: null })
  expect(job.run.value?.status).toBe('completed')
  expect(job.result.value).toEqual(RESULT)
  await flushPromises()
  expect(job.run.value?.finished_at).toBe('2026-12-28 16:54:00')
  sockets[0].drop()
  await second()
  expect(job.reconnecting.value).toBe(false)
  expect(sockets).toHaveLength(1)
})

it('loads the result of a finished run from its job', async () => {
  mockFetch({
    [RUN(4)]: { run: run(4, 'completed'), job_id: 'j4' },
    'GET /api/jobs/j4': { job_id: 'j4', state: 'completed', result: RESULT },
  })
  const { job } = await follow(4)
  expect(job.result.value).toEqual(RESULT)
  expect(sockets).toHaveLength(0)
})

it('shows a finished run whose job is gone', async () => {
  const api = mockFetch({ [RUN(4)]: { run: run(4, 'completed', { summary: { groups_found: 3 } }), job_id: null } })
  const { job } = await follow(4)
  expect(job.run.value?.summary).toEqual({ groups_found: 3 })
  expect(job.result.value).toBeNull()
  expect(job.error.value).toBeNull()
  expect(api.calls).toHaveLength(1)
})

it('never falls back to running when the history lags', async () => {
  const api = mockFetch({ ...working })
  const { job } = await follow(4)
  sockets[0].send({ job_id: 'j4', state: 'failed', progress: null, result: null, error: 'boom' })
  await flushPromises()
  expect(job.run.value?.status).toBe('failed')
  expect(job.run.value?.summary?.error).toBe('boom')
  await second()
  expect(job.run.value?.status).toBe('failed')
  api.answers[RUN(4)] = { run: run(4, 'failed', { summary: { error: 'boom' } }), job_id: 'j4' }
  await second()
  expect(job.run.value?.finished_at).toBe('2026-12-28 16:54:00')
})

it('stops asking when the history never catches up', async () => {
  const api = mockFetch({ ...working })
  const { job } = await follow(4)
  sockets[0].send({ job_id: 'j4', state: 'cancelled' })
  await vi.advanceTimersByTimeAsync(20000)
  expect(job.run.value?.status).toBe('cancelled')
  expect(api.calls.filter((call) => call.url === '/api/history/4').length).toBeLessThanOrEqual(7)
})

it('reconnects and keeps the last progress', async () => {
  mockFetch({ ...working })
  const { job } = await follow(4)
  sockets[0].open()
  sockets[0].drop()
  expect(job.reconnecting.value).toBe(true)
  expect(job.progress.value).toEqual(PROGRESS)
  await second()
  expect(sockets).toHaveLength(2)
  sockets[1].open()
  expect(job.reconnecting.value).toBe(false)
})

it('shows the failure after a server restart', async () => {
  const api = mockFetch({ ...working })
  const { job } = await follow(4)
  sockets[0].drop()
  api.answers[RUN(4)] = { run: run(4, 'failed'), job_id: null }
  await second()
  expect(job.run.value?.status).toBe('failed')
  expect(job.reconnecting.value).toBe(false)
  expect(sockets).toHaveLength(1)
})

it('keeps trying while the server is unreachable', async () => {
  const api = mockFetch({ ...working })
  const { job } = await follow(4)
  sockets[0].drop()
  api.answers[RUN(4)] = 503
  await vi.advanceTimersByTimeAsync(5000)
  expect(job.run.value?.status).toBe('running')
  expect(job.reconnecting.value).toBe(true)
  expect(job.error.value).toBeNull()
  Object.assign(api.answers, working)
  await second()
  expect(sockets).toHaveLength(2)
})

it('starts clean when the run id changes', async () => {
  const api = mockFetch({
    ...working,
    [RUN(5)]: { run: run(5, 'running'), job_id: 'j5' },
    'GET /api/jobs/j5': 404,
  })
  const { job, runId } = await follow(4)
  let late!: (body: unknown) => void
  api.answers[RUN(5)] = () => new Promise((resolve) => { late = resolve })
  runId.value = 5
  await flushPromises()
  expect(sockets[0].closed).toBe(true)
  expect(job.run.value).toBeNull()
  expect(job.progress.value).toBeNull()
  runId.value = 4
  await flushPromises()
  late({ run: run(5, 'running'), job_id: 'j5' })
  await flushPromises()
  expect(job.run.value?.id).toBe(4)
})

it('does not show the run of another module', async () => {
  mockFetch({ [RUN(4)]: { run: run(4, 'completed', { module: 'scraper' }), job_id: null } })
  const { job } = await follow(4)
  expect(job.notFound.value).toBe(true)
  expect(job.run.value).toBeNull()
})

it('names a run that does not exist and a failed load', async () => {
  const api = mockFetch({ [RUN(5)]: 500 })
  const { job, runId } = await follow(4)
  expect(job.notFound.value).toBe(true)
  runId.value = 5
  await flushPromises()
  expect(job.notFound.value).toBe(false)
  expect(job.error.value).toBe('HTTP 500')
  runId.value = Number.NaN
  await flushPromises()
  expect(job.notFound.value).toBe(true)
  expect(api.calls).toHaveLength(2)
})

it('cancels the job of the run', async () => {
  const api = mockFetch({
    [RUN(4)]: { run: run(4, 'running', { module: 'searchmove' }), job_id: 'j4' },
    'GET /api/searchmove/jobs/j4': { job_id: 'j4', state: 'running', progress: PROGRESS },
    'DELETE /api/searchmove/jobs/j4': 204,
  })
  const { job } = await follow(4, 'searchmove')
  expect(sockets[0].url).toContain('/api/searchmove/ws/jobs/j4')
  await job.cancel()
  expect(api.sent('DELETE')).toHaveLength(1)
  api.answers['DELETE /api/searchmove/jobs/j4'] = 500
  await expect(job.cancel()).rejects.toThrow('HTTP 500')
})

it.each([502, 'offline'])('keeps trying when the first request fails (%s)', async (failure) => {
  const api = mockFetch({
    ...working,
    [RUN(4)]: failure === 'offline' ? () => { throw new TypeError('Failed to fetch') } : failure,
  })
  const { job } = await follow(4)
  expect(job.error.value).toBeTruthy()
  await second()
  expect(job.error.value).toBeTruthy()
  api.answers[RUN(4)] = working[RUN(4)]
  await second()
  expect(job.error.value).toBeNull()
  expect(job.run.value?.status).toBe('running')
  expect(sockets).toHaveLength(1)
})

it('does not repeat a first request the server rejected', async () => {
  const api = mockFetch({ [RUN(4)]: 403 })
  const { job } = await follow(4)
  await second()
  await second()
  expect(job.error.value).toBeTruthy()
  expect(api.sent('GET')).toHaveLength(1)
})
