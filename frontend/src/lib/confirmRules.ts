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

// Add Rating options that delete, rename or strip something, with their explanation
const RISKY_FLAGS: Record<string, string> = {
  '--remove-ratings': 'confirm.rating.removeRatings',
  '--remove-orphan-md': 'confirm.rating.removeOrphans',
  '--enable-rescraping': 'confirm.rating.rescrape',
  '--clean-nfo-filenames': 'confirm.rating.rename',
}

/** argparse also accepts abbreviations such as `--remove-rat`. */
function riskyFlags(flag: string): string[] {
  if (flag.length <= 2 || !flag.startsWith('--')) return []
  return Object.keys(RISKY_FLAGS).filter((full) => full.startsWith(flag))
}

function isRiskyFlag(flag: string): boolean {
  return riskyFlags(flag).length > 0
}

export function needsConfirm(module: HistoryModule, mode: string, flags: string[] = []): boolean {
  if (module === 'scraper') return false
  if (module === 'add_rating') return flags.some(isRiskyFlag)
  return !SILENT_MODES[module].includes(mode)
}

const t = i18n.global.t

function wording(module: HistoryModule, mode: string, flags: string[]): Omit<ConfirmOptions, 'details'> {
  if (module === 'add_rating') {
    const risky = [...new Set(flags.flatMap(riskyFlags))]
    return {
      title: t('confirm.rating.title'),
      text: risky.map((flag) => t(RISKY_FLAGS[flag])).join(' '),
      confirmLabel: risky.some((flag) => flag.startsWith('--remove-'))
        ? t('confirm.rating.label')
        : t('confirm.run.label'),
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
export function transcodedKind(kind: string): string {
  const key = `transcoded.kind.${kind}`
  return i18n.global.te(key, 'de') ? t(key) : kind
}

/** One line per group of a single-movie run: suggestion and, if different, chosen target. */
export function targetLines(targets: unknown): string[] {
  if (!targets || typeof targets !== 'object') return []
  return Object.entries(targets).map(([id, target]) => {
    // the id is `<genre folder>|<suggested name>`
    const [root, name] = id.split('|')
    const group = name === undefined ? id : `${root}: ${name}`
    return name === target ? group : `${group} → ${target}`
  })
}
const MAX_TARGETS = 10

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
  const targets = targetLines(values.targets)
  const details = [
    // the dialog title already names the action in the other modules
    { label: t('confirm.action'), value: module === 'move_transcoded' ? transcodedKind(mode) : '' },
    { label: t('transcoded.audit.approvals'), value: typeof values.approvals === 'number' ? String(values.approvals) : '' },
    { label: t('confirm.source'), value: text('source', 'source_dir') },
    { label: t('confirm.target'), value: mode === 'delete' ? '' : text('target', 'dest') },
    // the server filters merge runs only; older collapse runs may still store it
    { label: t('confirm.only'), value: mode.startsWith('merge') ? text('only') : '' },
    { label: t('confirm.retryRun'), value: text('retry_run') },
    { label: t('confirm.undoFile'), value: text('undo_file') },
    {
      label: t('transcoded.targets'),
      value: [
        ...targets.slice(0, MAX_TARGETS),
        ...(targets.length > MAX_TARGETS ? [t('transcoded.moreTargets', { n: targets.length - MAX_TARGETS })] : []),
      ].join('\n'),
    },
    { label: t('confirm.options'), value: flags.filter(isRiskyFlag).join(' ') },
  ].filter((detail) => detail.value)

  return useConfirm().confirm({ ...wording(module, mode, flags), details })
}
