import { jsonBody, readJson } from '../lib/api'
import { confirmStart, type HistoryModule } from '../lib/confirmRules'
import { MODULE_PATHS } from '../lib/modules'
import type { RunHistoryEntry } from '../types'

/** Actions on the runs of one module. */
export function useModuleRuns(module: HistoryModule) {
  /** Start the run again; null when the user declined. */
  async function repeat(run: RunHistoryEntry, mode?: string): Promise<number | null> {
    if (!(await confirmStart(module, mode ?? run.mode, run.params))) return null
    const res = await fetch(`/api/history/${run.id}/rerun`, {
      method: 'POST', ...jsonBody(mode ? { mode } : {}),
    })
    return Number((await readJson<{ run_id: string }>(res)).run_id)
  }

  /** Cancel a run of a module whose runs are CLI processes. */
  async function cancel(runId: number): Promise<void> {
    const res = await fetch(`${MODULE_PATHS[module].api}/runs/${runId}`, { method: 'DELETE' })
    if (!res.ok) await readJson(res)
  }

  return { repeat, cancel }
}
