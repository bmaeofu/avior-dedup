import { i18n } from '../i18n'
import { useConfirm, type ConfirmOptions } from '../composables/useConfirm'

/** Module names as stored in the run history. */
export type HistoryModule = 'dedup' | 'searchmove' | 'add_rating' | 'scraper' | 'move_transcoded'

// Modes that only read, check or copy. Everything else asks, so a mode added
// later cannot change files without a question.
const SILENT_MODES: Record<'dedup' | 'searchmove' | 'move_transcoded', string[]> = {
  dedup: ['f'],
  searchmove: ['test', 'copy'],
  move_transcoded: ['scan', 'merge_check', 'collapse_check', 'single_movie_check', 'reclassify_audit'],
}

const REMOVING_FLAGS = ['--remove-ratings', '--remove-orphan-md']

/** argparse also accepts abbreviations such as `--remove-rat`. */
function isRemovingFlag(flag: string): boolean {
  return flag.length > 2 && flag.startsWith('--') && REMOVING_FLAGS.some((full) => full.startsWith(flag))
}

export function needsConfirm(module: HistoryModule, mode: string, flags: string[] = []): boolean {
  if (module === 'scraper') return false
  if (module === 'add_rating') return flags.some(isRemovingFlag)
  return !SILENT_MODES[module].includes(mode)
}

const t = i18n.global.t

function wording(module: HistoryModule, mode: string): Omit<ConfirmOptions, 'details'> {
  if (module === 'add_rating') {
    return {
      title: t('confirm.remove.title'),
      text: t('confirm.remove.text'),
      confirmLabel: t('confirm.remove.label'),
      danger: true,
    }
  }
  if (module === 'searchmove' && mode === 'delete') {
    return {
      title: t('confirm.delete.title'),
      text: t('confirm.delete.text'),
      confirmLabel: t('confirm.delete.label'),
      danger: true,
    }
  }
  if ((module === 'searchmove' && mode === 'move') || (module === 'dedup' && mode === 'm')) {
    return {
      title: t('confirm.move.title'),
      text: module === 'dedup' ? t('confirm.move.textDedup') : t('confirm.move.textSearch'),
      confirmLabel: t('confirm.move.label'),
    }
  }
  if (mode === 'undo' || mode === 'reclassify_undo') {
    return {
      title: t('confirm.undo.title'),
      text: t('confirm.undo.text'),
      confirmLabel: t('confirm.undo.label'),
    }
  }
  return {
    title: t('confirm.run.title'),
    text: mode === 'collapse_apply' ? t('confirm.run.textCollapse') : t('confirm.run.text'),
    confirmLabel: t('confirm.run.label'),
  }
}

/** Readable name of a Move Transcoded run kind; unknown kinds stay as they are. */
function actionName(kind: string): string {
  const key = `confirm.kind.${kind}`
  return i18n.global.te(key, 'de') ? t(key) : kind
}

/** Resolves true when the run may start; asks only when it changes something. */
export async function confirmStart(
  module: HistoryModule,
  mode: string,
  params: object = {},
): Promise<boolean> {
  const values = params as Record<string, unknown>
  const flags = Array.isArray(values.flags) ? values.flags.map(String) : []
  if (!needsConfirm(module, mode, flags)) return true

  const text = (...keys: string[]) => {
    const found = keys.map((key) => values[key]).find((value) => typeof value === 'string' && value.trim())
    return typeof found === 'string' ? found.trim() : ''
  }
  const details = [
    // the dialog title already names the action in the other modules
    { label: t('confirm.action'), value: module === 'move_transcoded' ? actionName(mode) : '' },
    { label: t('confirm.source'), value: text('source', 'source_dir') },
    { label: t('confirm.target'), value: mode === 'delete' ? '' : text('target', 'dest') },
    // the server filters merge runs only; older collapse runs may still store it
    { label: t('confirm.only'), value: mode.startsWith('merge') ? text('only') : '' },
    { label: t('confirm.retryRun'), value: text('retry_run') },
    { label: t('confirm.undoFile'), value: text('undo_file') },
    { label: t('confirm.options'), value: flags.filter(isRemovingFlag).join(' ') },
  ].filter((detail) => detail.value)

  return useConfirm().confirm({ ...wording(module, mode), details })
}
