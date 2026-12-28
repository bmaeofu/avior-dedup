import { jsonBody, readJson, streamRun as streamRunSocket } from '../lib/api'
import type { AddRatingInfo, AddRatingRequest, SourceDir, RunHistoryEntry } from '../types'

export interface AddRatingRunResponse {
  run: RunHistoryEntry
  lines: string[]
}

export function useAddRating() {
  async function start(req: AddRatingRequest): Promise<string> {
    const res = await fetch('/api/addrating/jobs', { method: 'POST', ...jsonBody(req) })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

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

  async function loadInfo(): Promise<AddRatingInfo> {
    const res = await fetch('/api/addrating/info')
    return readJson<AddRatingInfo>(res)
  }

  async function loadSourceDirs(): Promise<SourceDir[]> {
    const res = await fetch('/api/addrating/source-dirs')
    const data = await readJson<{ dirs: SourceDir[] }>(res)
    return data.dirs
  }

  async function saveSourceDir(path: string): Promise<SourceDir> {
    const res = await fetch('/api/addrating/source-dirs', { method: 'POST', ...jsonBody({ path }) })
    const data = await readJson<{ dir: SourceDir }>(res)
    return data.dir
  }

  async function deleteSourceDir(id: number): Promise<void> {
    const res = await fetch(`/api/addrating/source-dirs/${id}`, { method: 'DELETE' })
    if (!res.ok && res.status !== 204) await readJson(res)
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
    start,
    cancel,
    retry,
    loadRun,
    loadInfo,
    loadSourceDirs,
    saveSourceDir,
    deleteSourceDir,
    streamRun,
  }
}
