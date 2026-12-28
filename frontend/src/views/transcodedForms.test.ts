import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { chooseFromMenu } from '../test/menu'
import { mountApp } from '../test/mount'
import MoveTranscodedDuplicatesView from './MoveTranscodedDuplicatesView.vue'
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

// --- merge, collapse, single movie folders: what the server receives ---

const GROUPS = [
  { id: 'KrimiHD|Tatort', root: 'KrimiHD', proposed_target: 'Tatort', target_exists: true, target_options: ['Tatort', 'Tatort neu'],
    directories: [{ name: 'Tatort - A', movie: 'A.mkv', siblings: 2 }, { name: 'Tatort - B', movie: 'B.mkv', movies: ['B.mkv', 'B2.mkv'], siblings: 1 }] },
  { id: 'DokHD|Terra X', root: 'DokHD', proposed_target: 'Terra X', target_exists: false, target_options: [], llm_reason: 'gleiche Reihe',
    directories: [{ name: 'Terra X - C', movie: 'C.mkv', siblings: 0 }] },
]
const REPORT = (name: string) => ({ report_path: '', summary_path: '', report: `Bericht ${name}`, summary: `Kurz ${name}\n` })
const DUPLICATES = {
  ...START,
  'GET /api/movetranscoded/merge-report': REPORT('merge'),
  'GET /api/movetranscoded/collapse-report': REPORT('collapse'),
  'GET /api/movetranscoded/single-movie-report': REPORT('single'),
  'GET /api/movetranscoded/single-movie-dirs': { groups: GROUPS },
  'GET /api/movetranscoded/single-movie-dirs?llm=1': { groups: GROUPS },
}
const ONLY = /^(Merge: nur diese|Nur diese Gruppen)/
const COMBINE = /^(Ausgewählte zusammenfassen|Zusammenfassen)/
const TARGET = /Gemeinsames Zielverzeichnis/
const groupBox = (index: number) => wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')[index]

it('merge sends the trimmed group filter', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await field(ONLY).setValue(' Tatort ')
  await press(/^Merge prüfen/)
  expect(api.sent('POST')[0].body).toEqual({ kind: 'merge_check', only: 'Tatort' })
})

it('merge sends no empty filter', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await field(ONLY).setValue('  ')
  await press(/^Merge anwenden/, true)
  expect(api.sent('POST')[0].body).toEqual({ kind: 'merge_apply' })
})

it.each([[/^Collapse prüfen/, 'collapse_check'], [/^Collapse anwenden/, 'collapse_apply']])(
  '%s never sends the group filter', async (label, kind) => {
    const api = mockFetch({ ...DUPLICATES })
    await show(MoveTranscodedDuplicatesView)
    await field(ONLY).setValue('Tatort')
    await press(label, true)
    expect(api.sent('POST')[0].body).toEqual({ kind })
  })

it('sends the chosen groups with their targets', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await groupBox(0).setValue(true)
  await field(TARGET).setValue(' Tatort neu ')
  await field(TARGET).trigger('blur')
  await press(COMBINE, true)
  expect(api.sent('POST')[0].body).toEqual({ kind: 'single_movie_apply', targets: { 'KrimiHD|Tatort': 'Tatort neu' } })
})

// --- merge, collapse, single movie folders: behaviour ---

it('puts each apply next to its check and colours it as a warning', async () => {
  mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  const labels = wrapper.findAll('button').map((b) => b.text()).filter((l) => /^(Merge|Collapse) /.test(l))
  expect(labels).toEqual(['Merge prüfen', 'Merge anwenden', 'Collapse prüfen', 'Collapse anwenden'])
  expect(button(/^Merge anwenden$/).classes()).toContain('bg-warning')
  expect(wrapper.text()).toContain('Kurz merge')
})

it('shows the chosen groups and targets in the question', async () => {
  mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await groupBox(0).setValue(true)
  await groupBox(1).setValue(true)
  await field(TARGET).setValue('Tatort neu')
  await field(TARGET).trigger('blur')
  await press(/^Zusammenfassen \(2\)$/)
  const detail = current.value!.details!.find((d) => d.label === 'Ziele')!
  expect(detail.value).toBe('KrimiHD: Tatort → Tatort neu\nDokHD: Terra X')
})

it('names the group whose target is empty', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await groupBox(0).setValue(true)
  await field(TARGET).setValue('')
  await field(TARGET).trigger('blur')
  await press(/^Zusammenfassen/)
  expect(current.value).toBeNull()
  expect(api.sent('POST')).toEqual([])
  expect(wrapper.text()).toContain('Bitte ein Zielverzeichnis angeben.')
})

it('cannot combine without a chosen group', async () => {
  mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  expect(locked(/^Zusammenfassen \(0\)$/)).toBe(true)
})

it('keeps chosen groups and typed targets when the suggestions are loaded again', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  await groupBox(0).setValue(true)
  await field(TARGET).setValue('Mein Ziel')
  await field(TARGET).trigger('blur')
  await press(/^Vorschläge neu laden$/)
  expect(button(COMBINE).text()).toBe('Zusammenfassen (1)')
  await press(COMBINE, true)
  expect(api.sent('POST')[0].body).toMatchObject({ targets: { 'KrimiHD|Tatort': 'Mein Ziel' } })
})

it('sends the id the server knows for a suggestion the language model changed', async () => {
  // the model renames the group, the run computes its groups without the model
  const changed = { ...GROUPS[0], id: 'KrimiHD|Tatort Münster', proposed_target: 'Tatort Münster', llm_reason: 'Team' }
  const api = mockFetch({ ...DUPLICATES, 'GET /api/movetranscoded/single-movie-dirs?llm=1': { groups: [changed] } })
  await show(MoveTranscodedDuplicatesView)
  await press(/^Durch Sprachmodell prüfen$/)
  expect(wrapper.text()).toContain('Team')
  await groupBox(0).setValue(true)
  await press(COMBINE, true)
  expect(api.sent('POST')[0].body).toEqual({
    kind: 'single_movie_apply', targets: { 'KrimiHD|Tatort': 'Tatort Münster' },
  })
})

it('says that the language model may take a while and stays usable', async () => {
  let answer!: (body: unknown) => void
  mockFetch({
    ...DUPLICATES,
    'GET /api/movetranscoded/single-movie-dirs?llm=1': () => new Promise((resolve) => { answer = resolve }),
  })
  await show(MoveTranscodedDuplicatesView)
  await press(/^Durch Sprachmodell prüfen$/)
  expect(wrapper.text()).toContain('Das Sprachmodell prüft die Vorschläge. Das kann einige Minuten dauern.')
  expect(locked(/^Merge prüfen$/)).toBe(false)
  answer({ groups: [] })
  await flushPromises()
  expect(wrapper.text()).toContain('Keine Einzel-Film-Ordner gefunden, die zusammengehören.')
})

it('says when a report cannot be read instead of claiming there is none', async () => {
  mockFetch({
    ...DUPLICATES, 'GET /api/movetranscoded/merge-report': 500,
    'GET /api/movetranscoded/collapse-report': { report_path: '', summary_path: '', report: '', summary: '' },
  })
  await show(MoveTranscodedDuplicatesView)
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(wrapper.text().match(/Noch kein Bericht\./g)).toHaveLength(1)
})

it('duplicates page points to a run that is still working', async () => {
  mockFetch({ ...DUPLICATES, 'GET /api/history?module=move_transcoded': { runs: [RUNNING] } })
  await show(MoveTranscodedDuplicatesView)
  expect(wrapper.find('a[href="/movetranscoded/runs/12"]').exists()).toBe(true)
})

it.each([[MoveTranscodedView, SCAN], [MoveTranscodedDuplicatesView, /^Merge prüfen$/]])(
  'links to a run that was started elsewhere after the page was opened', async (view, label) => {
    const api = mockFetch({ ...DUPLICATES, [POST]: 409 })
    await show(view)
    expect(wrapper.find('a[href="/movetranscoded/runs/12"]').exists()).toBe(false)
    api.answers['GET /api/history?module=move_transcoded'] = { runs: [RUNNING] }
    await press(label)
    await flushPromises()
    expect(wrapper.find('a[href="/movetranscoded/runs/12"]').exists()).toBe(true)
  })

it('loads a report again on request', async () => {
  const api = mockFetch({ ...DUPLICATES })
  await show(MoveTranscodedDuplicatesView)
  api.answers['GET /api/movetranscoded/merge-report'] = REPORT('neu')
  await wrapper.findAll('button[aria-label="Bericht neu laden"]')[0].trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('Kurz neu')
})
