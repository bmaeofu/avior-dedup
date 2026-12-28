import { i18n } from '../i18n'
import { jsonBody, readJson, streamRun } from '../lib/api'
import { confirmStart, type HistoryModule } from '../lib/confirmRules'
import { MODULE_PATHS } from '../lib/modules'
import type { RunHistoryEntry } from '../types'

function runNumber(value: unknown): number {
  const id = Number(value ?? undefined)
  if (!Number.isInteger(id)) throw new Error(i18n.global.t('common.badAnswer'))
  return id
}

/** Actions on the runs of one module. */
export function useModuleRuns(module: HistoryModule) {
  /** Start a run; null when the user declined. `about` is only shown in the question. */
  async function start(request: object, mode = 'run', about: object = {}): Promise<number | null> {
    if (!(await confirmStart(module, mode, { ...request, ...about }))) return null
    const res = await fetch(`${MODULE_PATHS[module].api}/jobs`, { method: 'POST', ...jsonBody(request) })
    const answer = await readJson<{ job_id: string; run_id?: string }>(res)
    // the job id of a CLI run is its run id
    return runNumber(answer.run_id ?? answer.job_id)
  }

  /** Start the run again; null when the user declined. */
  async function repeat(run: RunHistoryEntry, mode?: string): Promise<number | null> {
    if (!(await confirmStart(module, mode ?? run.mode, run.params))) return null
    const res = await fetch(`/api/history/${run.id}/rerun`, {
      method: 'POST', ...jsonBody(mode ? { mode } : {}),
    })
    return runNumber((await readJson<{ run_id: string }>(res)).run_id)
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
