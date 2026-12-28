import { jsonBody, readJson, streamRun } from '../lib/api'
import { confirmStart, type HistoryModule } from '../lib/confirmRules'
import { MODULE_PATHS } from '../lib/modules'
import type { CliRunRequest, RunHistoryEntry } from '../types'

/** Actions on the runs of one module. */
export function useModuleRuns(module: HistoryModule) {
  /** Start a CLI run; null when the user declined. */
  async function start(request: CliRunRequest): Promise<number | null> {
    if (!(await confirmStart(module, 'run', request))) return null
    const res = await fetch(`${MODULE_PATHS[module].api}/jobs`, { method: 'POST', ...jsonBody(request) })
    // the job id of a CLI run is its run id
    return Number((await readJson<{ job_id: string }>(res)).job_id)
  }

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

  /** A run with its captured output (CLI modules). */
  async function load(runId: number): Promise<{ run: RunHistoryEntry; lines: string[] }> {
    return readJson(await fetch(`${MODULE_PATHS[module].api}/runs/${runId}`))
  }

  /** Follow the output of a run (CLI modules); returns a close function. */
  function stream(
    runId: number,
    onLine: (line: string) => void,
    onStatus: (state: string, error: string | null) => void,
    onReplay: () => void,
    onDisconnect: () => void,
  ): () => void {
    return streamRun(
      `${MODULE_PATHS[module].api}/ws/runs/${runId}`, onLine, onStatus, onReplay, onDisconnect)
  }

  return { start, repeat, cancel, load, stream }
}
