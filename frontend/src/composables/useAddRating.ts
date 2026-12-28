import { jsonBody, readJson, streamRun as streamRunSocket } from '../lib/api'
import type { RunHistoryEntry } from '../types'

export interface AddRatingRunResponse {
  run: RunHistoryEntry
  lines: string[]
}

export function useAddRating() {
  async function cancel(runId: number): Promise<void> {
    const res = await fetch(`/api/addrating/runs/${runId}`, { method: 'DELETE' })
    if (!res.ok && res.status !== 204) await readJson(res)
  }

  async function retry(runId: number): Promise<string> {
    const res = await fetch(`/api/history/${runId}/rerun`, { method: 'POST', ...jsonBody({}) })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

  async function loadRun(runId: number): Promise<AddRatingRunResponse> {
    const res = await fetch(`/api/addrating/runs/${runId}`)
    return readJson<AddRatingRunResponse>(res)
  }

  function streamRun(
    runId: number,
    onLine: (line: string) => void,
    onStatus: (state: string, error: string | null) => void,
    onReplay: () => void,
    onDisconnect: () => void,
  ): () => void {
    return streamRunSocket(`/api/addrating/ws/runs/${runId}`, onLine, onStatus, onReplay, onDisconnect)
  }

  return {
    cancel,
    retry,
    loadRun,
    streamRun,
  }
}
