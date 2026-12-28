import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import type { RunHistoryEntry } from '../types'

/** What the run list and the run page show of a CLI run's parameters. */
export function useCliRunFields() {
  const { t } = useI18n()

  const source = (run: RunHistoryEntry) => String(run.params.source_dir ?? '')
  const output = (run: RunHistoryEntry) => String(run.params.output_file ?? '')
  const flags = (run: RunHistoryEntry) =>
    Array.isArray(run.params.flags) ? run.params.flags.join(' ') : ''

  const columns = computed(() => [
    { key: 'source', title: t('run.source'), value: source },
    { key: 'output', title: t('run.output'), value: output },
  ])
  const rowDetails = (run: RunHistoryEntry) => [{ label: t('run.flags'), value: flags(run) }]
  const pageDetails = (run: RunHistoryEntry) => [
    { label: t('run.source'), value: source(run) },
    { label: t('run.output'), value: output(run) },
    ...rowDetails(run),
  ]

  return { columns, rowDetails, pageDetails }
}
