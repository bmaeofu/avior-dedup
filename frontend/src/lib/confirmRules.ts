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

const TRANSCODED_ACTIONS: Record<string, string> = {
  apply: 'Plan anwenden',
  undo: 'Plan-Lauf rückgängig machen',
  merge_apply: 'Merge anwenden',
  collapse_apply: 'Collapse anwenden',
  single_movie_apply: 'Einzel-Film-Ordner zusammenfassen',
  reclassify_apply: 'Freigegebene Moves ausführen',
  reclassify_retry: 'Fehlgeschlagene Moves erneut ausführen',
  reclassify_undo: 'Audit-Moves rückgängig machen',
}

function wording(module: HistoryModule, mode: string): Omit<ConfirmOptions, 'details'> {
  if (module === 'add_rating') {
    return {
      title: 'Daten entfernen?',
      text: 'Dieser Lauf entfernt Bewertungen oder verwaiste Metadaten.',
      confirmLabel: 'Entfernen',
      danger: true,
    }
  }
  if (module === 'searchmove' && mode === 'delete') {
    return {
      title: 'Dateien löschen?',
      text: 'Alle Treffer werden gelöscht.',
      confirmLabel: 'Löschen',
      danger: true,
    }
  }
  if ((module === 'searchmove' && mode === 'move') || (module === 'dedup' && mode === 'm')) {
    return {
      title: 'Dateien verschieben?',
      text: module === 'dedup'
        ? 'Gefundene Duplikate werden in das Zielverzeichnis verschoben.'
        : 'Alle Treffer werden in das Zielverzeichnis verschoben.',
      confirmLabel: 'Verschieben',
    }
  }
  if (mode === 'undo' || mode === 'reclassify_undo') {
    return {
      title: 'Verschiebungen rückgängig machen?',
      text: 'Die Dateien werden an ihren vorherigen Ort zurückverschoben.',
      confirmLabel: 'Rückgängig machen',
    }
  }
  return {
    title: 'Aktion ausführen?',
    text: 'Dieser Lauf verändert Dateien oder Verzeichnisse.',
    confirmLabel: 'Ausführen',
  }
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
    { label: 'Aktion', value: module === 'move_transcoded' ? TRANSCODED_ACTIONS[mode] ?? mode : '' },
    { label: 'Quelle', value: text('source', 'source_dir') },
    { label: 'Ziel', value: mode === 'delete' ? '' : text('target', 'dest') },
    { label: 'Nur Gruppen', value: text('only') },
    { label: 'Undo-Datei', value: text('undo_file') },
    { label: 'Optionen', value: flags.filter(isRemovingFlag).join(' ') },
  ].filter((detail) => detail.value)

  return useConfirm().confirm({ ...wording(module, mode), details })
}
