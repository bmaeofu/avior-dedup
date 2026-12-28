import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { chooseFromMenu } from '../test/menu'
import { mountApp } from '../test/mount'
import MoveTranscodedView from './MoveTranscodedView.vue'

const POST = 'POST /api/movetranscoded/jobs'
const START = {
  'GET /api/movetranscoded/status': {
    status: 'ok', application: 'move_transcoded', version: '1.2.3', commit: 'abc', config_path: '/config/c.yaml', last_job: null,
  },
  'GET /api/movetranscoded/undo-history': { files: ['/state/undo.txt', '/state/undo_002.txt', '/state/undo_001.txt'] },
  'GET /api/history?module=move_transcoded': { runs: [] },
  [POST]: { job_id: '7' },
}
const RUNNING = {
  id: 12, module: 'move_transcoded', mode: 'scan', status: 'running', params: {}, created_at: '', finished_at: null, summary: null,
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const button = (label: RegExp) => wrapper.findAll('button').find((b) => label.test(b.text()))!
const locked = (label: RegExp) => button(label).attributes('disabled') !== undefined
function field(label: RegExp, tag = 'input') {
  const found = wrapper.findAll('.v-input')
    .find((input) => input.findAll('label').some((l) => label.test(l.text())))
  if (!found) throw new Error(`no field ${label}`)
  return found.find<HTMLInputElement>(tag)
}
async function press(label: RegExp, agree?: boolean) {
  await button(label).trigger('click')
  await flushPromises()
  if (agree !== undefined && current.value) {
    settle(agree)
    await flushPromises()
  }
}
const show = async (view: unknown) => {
  const app = await mountApp(view as never)
  wrapper = app.wrapper
  return app.router
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  if (current.value) settle(false)
  wrapper.unmount()
  vi.unstubAllGlobals()
})

// --- scan, apply, undo: what the server receives ---

const SCAN = /^Scan( \/ Plan| starten)$/
const APPLY = /^Apply( starten)?$/
const UNDO = /^Undo( starten)?$/

it.each([['scan', SCAN], ['apply', APPLY], ['undo', UNDO]])('%s sends only its kind', async (kind, label) => {
  const api = mockFetch({ ...START })
  await show(MoveTranscodedView)
  await press(label, true)
  expect(api.sent('POST').map((call) => call.body)).toEqual([{ kind }])
})

it('undo sends the chosen file', async () => {
  const api = mockFetch({ ...START })
  await show(MoveTranscodedView)
  await field(/^Undo-Datei$/).trigger('mousedown')
  await chooseFromMenu(/undo_002\.txt/)
  await press(UNDO, true)
  expect(api.sent('POST')[0].body).toEqual({ kind: 'undo', undo_file: '/state/undo_002.txt' })
})

// --- scan, apply, undo: behaviour ---

it('explains scan, apply and undo next to their buttons', async () => {
  mockFetch({ ...START })
  await show(MoveTranscodedView)
  expect(wrapper.text()).toContain('Sucht neue Aufnahmen und schreibt den Plan')
  // the scan moves all of these into a dated folder, out of reach of the app
  expect(wrapper.text()).toContain('Undo-Dateien, Audit-Bericht und Freigaben')
  expect(wrapper.text()).toContain('to_be_moved.txt')
  expect(wrapper.find('a[href="/movetranscoded/plan"]').exists()).toBe(true)
  expect(button(SCAN).classes()).toContain('bg-primary')
  expect(button(APPLY).classes()).toContain('bg-warning')
  expect(button(UNDO).classes()).toContain('bg-warning')
  expect(wrapper.text()).toContain('/config/c.yaml')
  setLocale('en')
  await flushPromises()
  expect(wrapper.text()).toContain('Looks for new recordings and writes the plan')
})

it('opens the page of the new run, once', async () => {
  const api = mockFetch({ ...START })
  const router = await show(MoveTranscodedView)
  const start = button(SCAN).element as HTMLButtonElement
  start.click()
  start.click()
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/movetranscoded/runs/7'))
  expect(api.sent('POST')).toHaveLength(1)
})

it.each([['Aktion ausführen?', APPLY], ['Verschiebungen rückgängig machen?', UNDO]])(
  'asks "%s" and sends nothing when declined', async (title, label) => {
    const api = mockFetch({ ...START })
    await show(MoveTranscodedView)
    await press(label)
    expect(current.value?.title).toBe(title)
    settle(false)
    await flushPromises()
    expect(api.sent('POST')).toEqual([])
  })

it('keeps the chosen undo file when the start fails', async () => {
  const api = mockFetch({
    ...START,
    [POST]: () => new Response(JSON.stringify({ detail: 'A move_transcoded job is already running' }), { status: 409 }),
  })
  await show(MoveTranscodedView)
  await field(/^Undo-Datei$/).trigger('mousedown')
  await chooseFromMenu(/undo_002\.txt/)
  await press(UNDO, true)
  expect(wrapper.text()).toContain('Der Lauf konnte nicht gestartet werden: A move_transcoded job is already running')
  await press(UNDO, true)
  expect(api.sent('POST')[1].body).toEqual({ kind: 'undo', undo_file: '/state/undo_002.txt' })
})

it('does not offer undo without an undo file', async () => {
  mockFetch({ ...START, 'GET /api/movetranscoded/undo-history': { files: [] } })
  await show(MoveTranscodedView)
  expect(locked(UNDO)).toBe(true)
  expect(wrapper.text()).toContain('Es gibt keine Undo-Datei.')
})

it('asks for a file when only archives exist', async () => {
  const api = mockFetch({ ...START, 'GET /api/movetranscoded/undo-history': { files: ['/state/undo_002.txt'] } })
  await show(MoveTranscodedView)
  await press(UNDO)
  expect(current.value).toBeNull()
  expect(api.sent('POST')).toEqual([])
  expect(wrapper.text()).toContain('Bitte eine Undo-Datei auswählen.')
})

it('says when the undo files cannot be read and offers a retry', async () => {
  const api = mockFetch({ ...START, 'GET /api/movetranscoded/undo-history': 500 })
  await show(MoveTranscodedView)
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(locked(UNDO)).toBe(true)
  expect(locked(SCAN)).toBe(false)
  api.answers['GET /api/movetranscoded/undo-history'] = { files: ['/state/undo.txt'] }
  await press(/^Erneut laden$/)
  expect(locked(UNDO)).toBe(false)
})

it('points to a run that is still working', async () => {
  mockFetch({ ...START, 'GET /api/history?module=move_transcoded': { runs: [RUNNING] } })
  await show(MoveTranscodedView)
  expect(wrapper.find('a[href="/movetranscoded/runs/12"]').exists()).toBe(true)
})
