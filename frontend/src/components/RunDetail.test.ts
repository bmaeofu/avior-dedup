import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { nextTick, reactive } from 'vue'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import { mockWebSocket, type FakeWebSocket } from '../test/websocket'
import type { RunHistoryEntry } from '../types'
import RunDetail from './RunDetail.vue'

const run = (id: number, status: string): RunHistoryEntry => ({
  id, module: 'scraper', mode: 'run', status, params: { source_dir: '/media/a' },
  created_at: '2026-12-28 16:53:38', finished_at: status === 'running' ? null : '2026-12-28 16:54:00',
  summary: null,
})
const RUN = (id: number) => `GET /api/scraper/runs/${id}`

let wrapper: VueWrapper
let sockets: FakeWebSocket[]
let props: Record<string, unknown>
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)
async function show(runId: number) {
  props = reactive({
    module: 'scraper', runId,
    details: (r: RunHistoryEntry) => [{ label: 'Quelle', value: String(r.params.source_dir) }],
  })
  const app = await mountApp(RunDetail, { props })
  wrapper = app.wrapper
  return app.router
}

beforeEach(() => {
  setLocale('de')
  sockets = mockWebSocket()
})
afterEach(() => {
  wrapper.unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('streams a running run, offers cancel and shows the final status', async () => {
  const api = mockFetch({ [RUN(4)]: { run: run(4, 'running'), lines: [] } })
  await show(4)
  expect(sockets[0].url).toContain('/api/scraper/ws/runs/4')
  sockets[0].open()
  sockets[0].send({ type: 'log', line: 'erste Zeile' })
  await nextTick()
  expect(wrapper.find('pre').text()).toBe('erste Zeile')
  expect(button('Abbrechen')).toBeDefined()
  expect(button('Wiederholen')).toBeUndefined()

  api.answers[RUN(4)] = { run: run(4, 'completed'), lines: ['erste Zeile'] }
  sockets[0].send({ type: 'status', state: 'completed', error: null })
  await flushPromises()
  expect(wrapper.text()).toContain('Abgeschlossen')
  expect(wrapper.text()).toContain('28.12.2026, 16:54:00')
  expect(button('Abbrechen')).toBeUndefined()
})

it('shows a finished run and opens the repeated one without old lines', async () => {
  mockFetch({
    [RUN(4)]: { run: run(4, 'completed'), lines: ['alt'] },
    [RUN(5)]: { run: run(5, 'running'), lines: [] },
    'POST /api/history/4/rerun': { job_id: '5', run_id: '5' },
  })
  const router = await show(4)
  expect(wrapper.text()).toContain('/media/a')
  expect(sockets).toHaveLength(0)
  await button('Wiederholen')!.trigger('click')
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/scraper/runs/5'))
})

it('starts clean when the run id changes', async () => {
  mockFetch({
    [RUN(4)]: { run: run(4, 'running'), lines: [] },
    [RUN(5)]: { run: run(5, 'running'), lines: [] },
  })
  await show(4)
  sockets[0].open()
  sockets[0].send({ type: 'log', line: 'von Lauf 4' })
  props.runId = 5
  await flushPromises()
  expect(wrapper.text()).toContain('Lauf 5')
  expect(wrapper.text()).not.toContain('von Lauf 4')
  expect(sockets[0].closed).toBe(true)
  expect(sockets).toHaveLength(2)
})

it.each([[99, 1], [Number.NaN, 0]])('names a run that does not exist (%s)', async (id, requests) => {
  const api = mockFetch({})
  await show(id)
  expect(wrapper.text()).toContain('Dieser Lauf ist nicht vorhanden.')
  expect(wrapper.text()).not.toContain('geladen …')
  expect(wrapper.find('a[href="/scraper/runs"]').exists()).toBe(true)
  expect(api.calls).toHaveLength(requests)
})

it('names the reason when a run cannot be loaded', async () => {
  mockFetch({ [RUN(4)]: 500 })
  await show(4)
  expect(wrapper.text()).toContain('Der Lauf konnte nicht geladen werden: HTTP 500')
})

it('says that it reconnects and keeps the run running', async () => {
  vi.useFakeTimers()
  mockFetch({ [RUN(4)]: { run: run(4, 'running'), lines: ['a'] } })
  await show(4)
  sockets[0].open()
  sockets[0].drop()
  await nextTick()
  expect(wrapper.text()).toContain('Verbindung unterbrochen')
  expect(wrapper.text()).toContain('Läuft')
  await vi.advanceTimersByTimeAsync(1000)
  expect(sockets).toHaveLength(2)
  sockets[1].open()
  await nextTick()
  expect(wrapper.text()).not.toContain('Verbindung unterbrochen')
})

it('reports a cancel request that failed', async () => {
  mockFetch({ [RUN(4)]: { run: run(4, 'running'), lines: [] }, 'DELETE /api/scraper/runs/4': 500 })
  await show(4)
  await button('Abbrechen')!.trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('Der Abbruch hat nicht geklappt')
  expect(wrapper.text()).toContain('Läuft')
})

it('keeps the visible output while a reconnect replays it', async () => {
  vi.useFakeTimers()
  mockFetch({ [RUN(4)]: { run: run(4, 'running'), lines: ['a', 'b', 'c'] } })
  await show(4)
  sockets[0].drop()
  await vi.advanceTimersByTimeAsync(1000)
  sockets[1].open()
  const text = () => wrapper.find('pre').text()
  for (const line of ['a', 'b']) {
    sockets[1].send({ type: 'log', line })
    await nextTick()
    expect(text()).toBe('a\nb\nc')
  }
  sockets[1].send({ type: 'log', line: 'c' })
  sockets[1].send({ type: 'log', line: 'd' })
  await nextTick()
  expect(text()).toBe('a\nb\nc\nd')
})

it('does not carry a pending cancel over to another run', async () => {
  let answer!: (status: number) => void
  const api = mockFetch({
    [RUN(4)]: { run: run(4, 'running'), lines: [] },
    [RUN(5)]: { run: run(5, 'running'), lines: [] },
    'DELETE /api/scraper/runs/4': () => new Promise((resolve) => { answer = resolve }),
    'DELETE /api/scraper/runs/5': 204,
  })
  await show(4)
  await button('Abbrechen')!.trigger('click')
  props.runId = 5
  await flushPromises()
  answer(500)
  await flushPromises()
  expect(wrapper.text()).not.toContain('Der Abbruch hat nicht geklappt')
  await button('Abbrechen')!.trigger('click')
  expect(api.sent('DELETE').at(-1)!.url).toBe('/api/scraper/runs/5')
})

it('does not pull the user back after the page was left', async () => {
  let answer!: (body: unknown) => void
  mockFetch({
    [RUN(4)]: { run: run(4, 'completed'), lines: [] },
    'POST /api/history/4/rerun': () => new Promise((resolve) => { answer = resolve }),
  })
  const router = await show(4)
  await button('Wiederholen')!.trigger('click')
  await router.push('/other')
  answer({ job_id: '5', run_id: '5' })
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(router.currentRoute.value.path).toBe('/other')
})

it.each([
  ['exit code 1', 'Der Lauf ist fehlgeschlagen: Exit-Code 1'],
  ['boom', 'Der Lauf ist fehlgeschlagen: boom'],
])('names why a run failed, also after a reload (%s)', async (error, text) => {
  mockFetch({ [RUN(4)]: { run: { ...run(4, 'failed'), summary: { error } }, lines: [] } })
  await show(4)
  expect(wrapper.text()).toContain(text)
})

it('names the reason of a run that fails while it is watched', async () => {
  const api = mockFetch({ [RUN(4)]: { run: run(4, 'running'), lines: [] } })
  await show(4)
  api.answers[RUN(4)] = 500
  sockets[0].open()
  sockets[0].send({ type: 'status', state: 'failed', error: 'exit code 2' })
  await flushPromises()
  expect(wrapper.text()).toContain('Der Lauf ist fehlgeschlagen: Exit-Code 2')
})

it('keeps trying when the first request fails', async () => {
  vi.useFakeTimers()
  const api = mockFetch({ [RUN(4)]: 502 })
  await show(4)
  expect(wrapper.text()).toContain('Der Lauf konnte nicht geladen werden: HTTP 502')
  await vi.advanceTimersByTimeAsync(1000)
  expect(api.sent('GET').length).toBeGreaterThan(1)
  api.answers[RUN(4)] = { run: run(4, 'completed'), lines: ['da'] }
  await vi.advanceTimersByTimeAsync(1000)
  expect(wrapper.text()).toContain('Abgeschlossen')
  expect(wrapper.text()).not.toContain('HTTP 502')
})

it('does not repeat a first request the server rejected', async () => {
  vi.useFakeTimers()
  const api = mockFetch({ [RUN(4)]: 403 })
  await show(4)
  await vi.advanceTimersByTimeAsync(3000)
  expect(wrapper.text()).toContain('HTTP 403')
  expect(api.sent('GET')).toHaveLength(1)
})
