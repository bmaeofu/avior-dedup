import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { RunHistoryEntry } from '../types'
import { useFormat } from './useFormat'

type JobModule = 'dedup' | 'searchmove'

const MODES: Record<JobModule, string[]> = {
  dedup: ['f', 'm'],
  searchmove: ['test', 'copy', 'move', 'delete'],
}
const TARGET: Record<JobModule, string> = { dedup: 'target', searchmove: 'dest' }

/** Readable parameters and results of dedup and Search & Move runs. */
export function useJobRunFields(module: JobModule) {
  const { t, te } = useI18n()
  const { number } = useFormat()

  /** Text of a key that may not exist, for values that come from the server. */
  const known = (key: string, fallback: string) => (te(key, 'de') ? t(key) : fallback)

  const modeName = (mode: string) => known(`${module}.mode.${mode}`, mode)
  const modes = computed(() => MODES[module].map((value) => ({ title: modeName(value), value })))

  const source = (run: RunHistoryEntry) => String(run.params.source ?? '')
  const target = (run: RunHistoryEntry) => String(run.params[TARGET[module]] ?? '')

  function valueText(key: string, value: unknown): string {
    if (value === true) return t('common.yes')
    if (typeof value === 'number') return number(value)
    if (Array.isArray(value)) {
      return value
        .map((entry) => (key === 'selection_priorities' ? known(`dedup.priority.${entry}`, String(entry)) : String(entry)))
        .join(key === 'selection_priorities' ? ' › ' : ', ')
    }
    if (key === 'duptype') return known(`dedup.duptype.${value}`, String(value))
    return typeof value === 'object' ? JSON.stringify(value) : String(value)
  }

  const primary = (run: RunHistoryEntry) => [
    { label: t('run.mode'), value: modeName(run.mode) },
    { label: t('run.source'), value: source(run) },
    { label: t('run.target'), value: target(run) },
  ]

  /** All further parameters; empty and switched-off ones are left out. */
  const further = (run: RunHistoryEntry) =>
    Object.entries(run.params)
      .filter(([key]) => !['mode', 'source', TARGET[module]].includes(key))
      .filter(([, value]) => value !== null && value !== undefined && value !== '' && value !== false
        && !(Array.isArray(value) && value.length === 0))
      .map(([key, value]) => ({ label: known(`${module}.field.${key}`, key), value: valueText(key, value) }))

  function resultText(run: RunHistoryEntry): string {
    const summary = run.summary ?? {}
    if (typeof summary.error === 'string') return summary.error
    const found = module === 'dedup' ? summary.groups_found : summary.files_matched
    if (typeof found !== 'number') return ''
    return t(`${module}.result`, { n: number(found), files: number(Number(summary.files_scanned ?? 0)) }, found)
  }

  return { modes, modeName, source, target, primary, further, resultText }
}
