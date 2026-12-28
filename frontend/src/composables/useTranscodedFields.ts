import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { transcodedKind } from '../lib/confirmRules'
import type { RunHistoryEntry } from '../types'

/** What the run list and the run page show of a Move Transcoded run. */
export function useTranscodedFields() {
  const { t } = useI18n()

  const kind = (run: RunHistoryEntry) => transcodedKind(run.mode)
  const text = (value: unknown) => (typeof value === 'string' ? value : '')
  const targets = (value: unknown) => (value && typeof value === 'object'
    ? Object.entries(value).map(([group, target]) => `${group} → ${target}`).join('\n')
    : '')

  const columns = computed(() => [{ key: 'kind', title: t('confirm.action'), value: kind }])
  const rowDetails = ({ params }: RunHistoryEntry) => [
    { label: t('confirm.only'), value: text(params.only) },
    { label: t('confirm.undoFile'), value: text(params.undo_file) },
    { label: t('confirm.retryRun'), value: text(params.retry_run) },
    { label: t('transcoded.targets'), value: targets(params.targets) },
    { label: t('run.flags'), value: Array.isArray(params.flags) ? params.flags.join(' ') : '' },
  ].filter((detail) => detail.value)
  const pageDetails = (run: RunHistoryEntry) =>
    [{ label: t('confirm.action'), value: kind(run) }, ...rowDetails(run)]

  return { kindName: transcodedKind, columns, rowDetails, pageDetails }
}
