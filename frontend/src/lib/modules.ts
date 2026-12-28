import type { HistoryModule } from './confirmRules'

/** API prefix and page address of each module; the history uses its own names. */
export const MODULE_PATHS: Record<HistoryModule, { api: string; page: string }> = {
  dedup: { api: '/api', page: '' },
  searchmove: { api: '/api/searchmove', page: '/searchmove' },
  add_rating: { api: '/api/addrating', page: '/addrating' },
  scraper: { api: '/api/scraper', page: '/scraper' },
  move_transcoded: { api: '/api/movetranscoded', page: '/movetranscoded' },
}

export function runPath(module: HistoryModule, runId: number): string {
  return `${MODULE_PATHS[module].page}/runs/${runId}`
}
