import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import MoveTranscodedAuditView from './MoveTranscodedAuditView.vue'

const API = '/api/movetranscoded/'
const row = (id: string, category: string, extra = {}) => ({
  id, directory: `SerienHD/${id}`, current_root: 'SerienHD', proposed_target: 'KrimiHD', llm_genre: 'krimi',
  reason: `Grund ${id}`, evidence: 'EPG', category, scope: category === 'mixed' ? 'file' : 'directory',
  source_path: `/media/tv/SerienHD/${id}`, ...extra,
})
const ROWS = [row('a', 'correction'), row('b', 'correction', { proposed_target: 'DokHD' }), row('c', 'mixed'), row('d', 'review')]
const report = (approved: string[], extra = {}) => ({
  report: { generated: '2026-12-28T10:00:00', version: '1', roots: [], model: 'm', counts: { corrections: 2, mixed: 1, review: 1 }, rows: ROWS },
  approval: { generated: '', report_generated: '', rows: ROWS.filter((r) => approved.includes(r.id)) },
  stale: false, ...extra,
})
const AUDIT = {
  [`GET ${API}reclassify-report`]: report(['a', 'c']),
  [`GET ${API}reclassify-undo`]: { files: ['/state/reclassify_undo.txt'] },
  [`GET ${API}reclassify-error-logs`]: {
    logs: [{ name: 'reclassify_errors_run_12_x.log', run_id: '12', datetime: '2026-12-28T11:00:00', retries: 2 }],
  },
  [`GET ${API}reclassify-error-log?name=reclassify_errors_run_12_x.log`]: { name: 'x', content: 'RETRY /a' },
  'GET /api/history?module=move_transcoded': { runs: [] },
  [`PUT ${API}reclassify-approval`]: { status: 'saved', rows: 1 },
  [`POST ${API}jobs`]: { job_id: '7' },
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const buttons = (label: RegExp) => wrapper.findAll('button').filter((b) => label.test(b.text()))
const locked = (label: RegExp) => buttons(label)[0].attributes('disabled') !== undefined
async function press(label: RegExp, { index = 0, agree }: { index?: number; agree?: boolean } = {}) {
  await buttons(label)[index].trigger('click')
  await flushPromises()
  if (agree !== undefined && current.value) {
    settle(agree)
    await flushPromises()
  }
}
const box = (id: string) => wrapper.findAll('tbody tr').find((tr) => tr.text().includes(`SerienHD/${id}`))!
  .find<HTMLInputElement>('input[type="checkbox"]')
const show = async () => {
  const app = await mountApp(MoveTranscodedAuditView)
  wrapper = app.wrapper
  return app.router
}
const ids = (call: { body: unknown }) => (call.body as { rows: { id: string }[] }).rows.map((r) => r.id).sort()

beforeEach(() => setLocale('de'))
afterEach(() => {
  if (current.value) settle(false)
  wrapper.unmount()
  vi.unstubAllGlobals()
})

// --- what the server receives ---

const SAVE_ALL = /^(Freigaben speichern|Alle Freigaben speichern)/
const SAVE_SECTION = /^(Freigaben speichern|Abschnitt speichern)/
const MOVE = /^Moves ausführen/
// the old page had the same label at the top
const sectionOffset = () => (buttons(/^Alle Freigaben speichern/).length ? 0 : 1)

it('clears only after confirmation and preserves unsaved selections', async () => {
  const api = mockFetch({ ...AUDIT, [`DELETE ${API}reclassify-cache`]: { deleted: 2 } })
  await show()
  await box('b').setValue(true)
  await press(/^Audit-Cache löschen$/, { agree: false })
  expect(api.sent('DELETE')).toHaveLength(0)
  await press(/^Audit-Cache löschen$/, { agree: true })
  expect(api.sent('DELETE').map((call) => call.url)).toEqual([`${API}reclassify-cache`])
  expect(wrapper.text()).toContain('Audit-Cache gelöscht')
  expect(box('b').element.checked).toBe(true)
  expect(api.sent('PUT')).toHaveLength(0)
  expect(api.sent('POST')).toHaveLength(0)
})

it.each([
  [{ deleted: 0 }, 'Audit-Cache ist bereits leer'],
  [409, 'Move Transcoded läuft'],
  [500, 'Audit-Cache konnte nicht vollständig gelöscht werden'],
] as const)('reports cache deletion without an audit report: %s', async (answer, message) => {
  mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: 404, [`DELETE ${API}reclassify-cache`]: answer })
  await show()
  await press(/^Audit-Cache löschen$/, { agree: true })
  expect(wrapper.text()).toContain(message)
})
it('saves all approvals as rows with ids', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  await box('b').setValue(true)
  await press(SAVE_ALL)
  expect(api.sent('PUT')[0].body).toEqual({ rows: [{ id: 'a' }, { id: 'b' }, { id: 'c' }] })
})

it('saves one section and keeps the approvals of the others', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  await box('a').setValue(false)
  await box('b').setValue(true)
  await box('c').setValue(false)
  await press(SAVE_SECTION, { index: sectionOffset() })
  expect(ids(api.sent('PUT')[0])).toEqual(['b', 'c'])
})

it.each([
  [/^Audit starten$/, { kind: 'reclassify_audit' }],
  [MOVE, { kind: 'reclassify_apply' }],
  [/^Undo( starten)?$/, { kind: 'reclassify_undo' }],
  [/^Erneut ausführen$/, { kind: 'reclassify_retry', retry_run: '12' }],
])('%s sends its kind', async (label, body) => {
  const api = mockFetch({ ...AUDIT })
  const router = await show()
  await press(label, { agree: true })
  expect(api.sent('POST').map((call) => call.body)).toEqual([body])
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/movetranscoded/runs/7'))
})

// --- behaviour ---

it('cannot move while the selection differs from the saved approvals', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  expect(buttons(MOVE)[0].text()).toBe('Moves ausführen (2)')
  expect(locked(MOVE)).toBe(false)
  await box('b').setValue(true)
  expect(locked(MOVE)).toBe(true)
  expect(wrapper.text()).toContain('Die Auswahl ist noch nicht gespeichert.')
  api.answers[`GET ${API}reclassify-report`] = report(['a', 'b', 'c'])
  await press(SAVE_ALL)
  expect(locked(MOVE)).toBe(false)
  expect(buttons(MOVE)[0].text()).toBe('Moves ausführen (3)')
})

it('cannot move after a newer report until the approvals are saved again', async () => {
  const api = mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: report(['a'], { stale: true }) })
  await show()
  expect(locked(MOVE)).toBe(true)
  expect(wrapper.text()).toContain('Der Bericht ist neuer als die gespeicherten Freigaben.')
  expect(locked(SAVE_ALL)).toBe(false)
  api.answers[`GET ${API}reclassify-report`] = report(['a'])
  await press(SAVE_ALL)
  expect(api.sent('PUT')).toHaveLength(1)
  expect(locked(MOVE)).toBe(false)
})

it('cannot move without an approval', async () => {
  mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: report([]) })
  await show()
  expect(locked(MOVE)).toBe(true)
  expect(wrapper.text()).toContain('Es ist noch nichts freigegeben.')
})

it('selects the filtered rows of a section with one button', async () => {
  mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: report([]) })
  await show()
  await wrapper.findAll('.v-input').find((i) => i.text().includes('Suche in'))!.find('input').setValue('Grund b')
  expect(buttons(/^Alle freigeben$/)).toHaveLength(0)
  await press(/^Sichtbare auswählen \(1\)$/)
  expect(box('b').element.checked).toBe(true)
  await wrapper.findAll('.v-input').find((i) => i.text().includes('Suche in'))!.find('input').setValue('')
  expect(box('a').element.checked).toBe(false)
  await press(/^Auswahl aufheben$/)
  expect(box('b').element.checked).toBe(false)
})

it('keeps selected rows that the filter hides and says so', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  await wrapper.findAll('.v-input').find((i) => i.text().includes('Suche in'))!.find('input').setValue('Grund b')
  expect(wrapper.text()).toContain('1 ausgewählt, davon 1 ausgeblendet')
  await box('b').setValue(true)
  await press(SAVE_ALL)
  expect(ids(api.sent('PUT')[0])).toEqual(['a', 'b', 'c'])
})

it('sorts by every column with the keyboard', async () => {
  mockFetch({ ...AUDIT })
  await show()
  const table = wrapper.find('table')
  const order = () => table.findAll('tbody tr').map((tr) => /SerienHD\/(\w)/.exec(tr.text())![1])
  for (const name of ['Verzeichnis', 'Aktuell', 'Ziel', 'Genre', 'Begründung', 'Beleg']) {
    const head = table.findAll('th').find((th) => th.text().startsWith(name))!
    expect(head.find('button').exists()).toBe(true)
    expect(head.attributes('aria-sort')).toBeDefined()
  }
  const target = table.findAll('th').find((th) => th.text().startsWith('Ziel'))!
  await target.find('button').trigger('click')
  expect(target.attributes('aria-sort')).toBe('ascending')
  expect(order()).toEqual(['b', 'a'])
  await target.find('button').trigger('click')
  expect(target.attributes('aria-sort')).toBe('descending')
  expect(order()).toEqual(['a', 'b'])
})

it('says to run an audit only when there is no report', async () => {
  const api = mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: 404 })
  await show()
  expect(wrapper.text()).toContain('Es gibt noch keinen Audit-Bericht.')
  expect(wrapper.text()).not.toContain('HTTP 404')
  api.answers[`GET ${API}reclassify-report`] = () =>
    new Response(JSON.stringify({ detail: 'Configuration invalid: x' }), { status: 422 })
  await press(/^Neu laden$/)
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: Configuration invalid: x')
  expect(wrapper.text()).not.toContain('Es gibt noch keinen Audit-Bericht.')
})

it('shows error logs and undo files without a report', async () => {
  mockFetch({ ...AUDIT, [`GET ${API}reclassify-report`]: 404 })
  await show()
  expect(wrapper.text()).toContain('28.12.2026, 11:00:00')
  expect(locked(/^Undo starten$/)).toBe(false)
  await press(/^Anzeigen$/)
  expect(wrapper.text()).toContain('RETRY /a')
})

it('does not offer undo without the undo file of the last moves', async () => {
  mockFetch({ ...AUDIT, [`GET ${API}reclassify-undo`]: { files: ['/state/reclassify_undo_001.txt'] } })
  await show()
  expect(locked(/^Undo starten$/)).toBe(true)
})

it('asks before leaving with unsaved approvals', async () => {
  mockFetch({ ...AUDIT })
  const router = await show()
  await box('b').setValue(true)
  const left = router.push('/weg')
  await vi.waitFor(() => expect(current.value?.title).toBe('Ungespeicherte Änderungen verwerfen?'))
  settle(false)
  await left
  expect(box('b').element.checked).toBe(true)
})

it('keeps the selection when saving fails', async () => {
  mockFetch({ ...AUDIT, [`PUT ${API}reclassify-approval`]: 500 })
  await show()
  await box('b').setValue(true)
  await press(SAVE_ALL)
  expect(wrapper.text()).toContain('Speichern fehlgeschlagen: HTTP 500')
  expect(box('b').element.checked).toBe(true)
  expect(locked(MOVE)).toBe(true)
})

it('keeps unsaved changes when the report is loaded again', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  await box('b').setValue(true)
  api.answers[`GET ${API}reclassify-report`] = report(['a', 'c', 'd'])
  await press(/^Neu laden$/)
  expect(box('b').element.checked).toBe(true)
  expect(locked(MOVE)).toBe(true)
})

it('takes over approvals saved elsewhere when nothing was changed here', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  api.answers[`GET ${API}reclassify-report`] = report(['d'])
  await press(/^Neu laden$/)
  expect(box('a').element.checked).toBe(false)
  expect(box('d').element.checked).toBe(true)
  expect(locked(MOVE)).toBe(false)
})

it('does not move approvals that were saved elsewhere since the page was loaded', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  api.answers[`GET ${API}reclassify-report`] = report(['a', 'b', 'c'])
  await press(MOVE)
  expect(current.value).toBeNull()
  expect(api.sent('POST')).toEqual([])
  expect(wrapper.text()).toContain('Die Freigaben wurden inzwischen geändert.')
  expect(buttons(MOVE)[0].text()).toBe('Moves ausführen (3)')
  // now the page shows what would be moved
  await press(MOVE)
  expect(current.value?.details).toContainEqual({ label: 'Freigaben', value: '3' })
  settle(true)
  await flushPromises()
  expect(api.sent('POST')[0].body).toEqual({ kind: 'reclassify_apply' })
})

it('does not start moves when a newer report has appeared', async () => {
  const api = mockFetch({ ...AUDIT })
  await show()
  api.answers[`GET ${API}reclassify-report`] = report(['a', 'c'], { stale: true })
  await press(MOVE)
  expect(api.sent('POST')).toEqual([])
  expect(locked(MOVE)).toBe(true)
  expect(wrapper.text()).toContain('Der Bericht ist neuer als die gespeicherten Freigaben.')
})
