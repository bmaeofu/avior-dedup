import { beforeEach, describe, expect, it } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { confirmStart, needsConfirm, type HistoryModule } from './confirmRules'

const transcoded = (kinds: string[]) =>
  kinds.map((kind): [HistoryModule, string] => ['move_transcoded', kind])

const ASK: [HistoryModule, string][] = [
  ['dedup', 'm'], ['searchmove', 'move'], ['searchmove', 'delete'],
  ...transcoded(['apply', 'undo', 'merge_apply', 'collapse_apply', 'single_movie_apply',
    'reclassify_apply', 'reclassify_retry', 'reclassify_undo']),
  // unknown modes ask, to be on the safe side
  ['dedup', 'neu'], ['searchmove', 'neu'], ['move_transcoded', 'neu'],
]
const SILENT: [HistoryModule, string][] = [
  ['dedup', 'f'], ['searchmove', 'test'], ['searchmove', 'copy'],
  ...transcoded(['scan', 'merge_check', 'collapse_check', 'single_movie_check', 'reclassify_audit']),
  ['add_rating', 'run'], ['scraper', 'run'],
]

beforeEach(() => setLocale('de'))

describe('needsConfirm', () => {
  it.each(ASK)('%s/%s asks', (module, mode) => {
    expect(needsConfirm(module, mode)).toBe(true)
  })
  it.each(SILENT)('%s/%s starts immediately', (module, mode) => {
    expect(needsConfirm(module, mode)).toBe(false)
  })
  // argparse accepts unambiguous abbreviations
  it.each(['--remove-ratings', '--remove-orphan-md', '--remove-rat',
    '--enable-rescraping', '--enable-res', '--clean-nfo-filenames'])(
    'add_rating %s asks', (flag) => {
      expect(needsConfirm('add_rating', 'run', ['--recursive', flag])).toBe(true)
    })
  it('add_rating without removing flags starts immediately', () => {
    expect(needsConfirm('add_rating', 'run', ['--recursive', '--max-days', '0'])).toBe(false)
  })
})

describe('confirmStart', () => {
  it('resolves true without a dialog when nothing is changed', async () => {
    expect(await confirmStart('dedup', 'f', { source: '/a' })).toBe(true)
    expect(useConfirm().current.value).toBeNull()
  })

  it('names the source and warns in red before deleting', async () => {
    const { current, settle } = useConfirm()
    const answer = confirmStart('searchmove', 'delete', { source: '/a', dest: '/b' })
    expect(current.value).toMatchObject({ danger: true, confirmLabel: 'Löschen' })
    expect(current.value!.details).toEqual([{ label: 'Quelle', value: '/a' }])
    settle(false)
    expect(await answer).toBe(false)
  })

  it('names source and target before moving', async () => {
    const { current, settle } = useConfirm()
    const answer = confirmStart('dedup', 'm', { source: '/a', target: '/b' })
    expect(current.value!.confirmLabel).toBe('Verschieben')
    expect(current.value!.details).toEqual([
      { label: 'Quelle', value: '/a' }, { label: 'Ziel', value: '/b' }])
    settle(true)
    expect(await answer).toBe(true)
  })

  it('reads the flags of a repeated add_rating run', async () => {
    const { current, settle } = useConfirm()
    const answer = confirmStart('add_rating', 'run', { source_dir: '/a', flags: ['--remove-ratings'] })
    expect(current.value!.confirmLabel).toBe('Entfernen')
    settle(false)
    expect(await answer).toBe(false)
  })

  it('explains what each risky add_rating option does', () => {
    const { current, settle } = useConfirm()
    void confirmStart('add_rating', 'run', {
      source_dir: '/a', flags: ['--recursive', '--enable-rescraping', '--clean-nfo-filenames'],
    })
    expect(current.value!.text).toContain('Bilder gelöscht')
    expect(current.value!.text).toContain('umbenannt')
    expect(current.value!.text).not.toContain('Bewertungen')
    expect(current.value!.confirmLabel).toBe('Ausführen')
    expect(current.value!.details).toContainEqual(
      { label: 'Optionen', value: '--enable-rescraping --clean-nfo-filenames' })
    settle(false)
  })

  it('never claims a group filter for collapse, which the server ignores', async () => {
    const { current, settle } = useConfirm()
    void confirmStart('move_transcoded', 'collapse_apply', { only: 'Tatort' })
    expect(current.value!.details!.map((d) => d.value)).not.toContain('Tatort')
    expect(current.value!.text).toContain('alle Gruppen')
    settle(false)
  })

  it('names the group filter for merge', () => {
    const { current, settle } = useConfirm()
    void confirmStart('move_transcoded', 'merge_apply', { only: 'Tatort' })
    expect(current.value!.details).toContainEqual({ label: 'Nur Gruppen', value: 'Tatort' })
    settle(false)
  })

  it('names the run whose failed moves are retried', () => {
    const { current, settle } = useConfirm()
    void confirmStart('move_transcoded', 'reclassify_retry', { retry_run: '2026-12-01_10' })
    expect(current.value!.details).toContainEqual({ label: 'Fehler von Lauf', value: '2026-12-01_10' })
    settle(false)
  })

  it.each(['move', 'delete'])('%s says that associated files such as the video are included', (mode) => {
    const { current, settle } = useConfirm()
    void confirmStart('searchmove', mode, { source: '/a' })
    expect(current.value!.text).toContain('samt zugehöriger Dateien (Video')
    settle(false)
  })
})

it('lists at most ten targets in the question', () => {
  const { current, settle } = useConfirm()
  const targets = Object.fromEntries(Array.from({ length: 13 }, (_, i) => [`DokHD|G${i}`, `G${i}`]))
  void confirmStart('move_transcoded', 'single_movie_apply', { targets })
  const lines = current.value!.details!.find((d) => d.label === 'Ziele')!.value.split('\n')
  expect(lines).toHaveLength(11)
  expect(lines[10]).toBe('und 3 weitere')
  settle(false)
})
