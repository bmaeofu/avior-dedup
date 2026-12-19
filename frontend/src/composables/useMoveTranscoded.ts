import type {
  ReclassifyErrorLog,
  ReclassifyReportResponse,
  MoveTranscodedConfig,
  MoveTranscodedJobRequest,
  MoveTranscodedPlan,
  MoveTranscodedReport,
  MoveTranscodedSingleMovieGroup,
  MoveTranscodedStatus,
  RunHistoryEntry,
} from '../types'

export interface MoveTranscodedRunResponse {
  run: RunHistoryEntry
  lines: string[]
}

function errorMessage(data: unknown, status: number): string {
  if (data && typeof data === 'object') {
    if ('detail' in data && typeof data.detail === 'string') return data.detail
    if ('error' in data && typeof data.error === 'string') return data.error
  }
  return `HTTP ${status}`
}

async function readJson<T>(res: Response): Promise<T> {
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(errorMessage(data, res.status))
  }
  return data as T
}

function jsonBody(body: unknown): RequestInit {
  return {
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  }
}

export function useMoveTranscoded() {
  async function start(
    kind: string,
    payload?: {
      only?: string | null
      undo_file?: string | null
      targets?: Record<string, string> | null
      retry_run?: string | null
    },
  ): Promise<string> {
    const req: MoveTranscodedJobRequest = { kind: kind as MoveTranscodedJobRequest['kind'], ...payload }
    const res = await fetch('/api/movetranscoded/jobs', { method: 'POST', ...jsonBody(req) })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

  async function cancel(runId: number): Promise<void> {
    const res = await fetch(`/api/movetranscoded/runs/${runId}`, { method: 'DELETE' })
    if (!res.ok && res.status !== 204) await readJson(res)
  }

  async function retry(runId: number): Promise<string> {
    const res = await fetch(`/api/history/${runId}/rerun`, { method: 'POST', ...jsonBody({}) })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

  async function loadRun(runId: number): Promise<MoveTranscodedRunResponse> {
    const res = await fetch(`/api/movetranscoded/runs/${runId}`)
    return readJson<MoveTranscodedRunResponse>(res)
  }

  async function loadStatus(): Promise<MoveTranscodedStatus> {
    const res = await fetch('/api/movetranscoded/status')
    return readJson<MoveTranscodedStatus>(res)
  }

  async function loadPlan(): Promise<MoveTranscodedPlan> {
    const res = await fetch('/api/movetranscoded/plan')
    return readJson<MoveTranscodedPlan>(res)
  }

  async function loadPlanFile(name: string): Promise<string> {
    const res = await fetch(`/api/movetranscoded/plan-files/${name}`)
    const data = await readJson<{ name: string; content: string }>(res)
    return data.content
  }

  async function savePlanFile(name: string, content: string): Promise<number> {
    const res = await fetch(`/api/movetranscoded/plan-files/${name}`, { method: 'PUT', ...jsonBody({ content }) })
    const data = await readJson<{ lines: number }>(res)
    return data.lines
  }

  async function loadReclassifyReport(): Promise<ReclassifyReportResponse> {
    const res = await fetch('/api/movetranscoded/reclassify-report')
    return readJson<ReclassifyReportResponse>(res)
  }

  async function saveReclassifyApproval(ids: string[]): Promise<number> {
    const res = await fetch('/api/movetranscoded/reclassify-approval', {
      method: 'PUT', ...jsonBody({ rows: ids.map((id) => ({ id })) }),
    })
    const data = await readJson<{ rows: number }>(res)
    return data.rows
  }

  async function loadReclassifyErrorLogs(): Promise<ReclassifyErrorLog[]> {
    const res = await fetch('/api/movetranscoded/reclassify-error-logs')
    const data = await readJson<{ logs: ReclassifyErrorLog[] }>(res)
    return data.logs
  }

  async function loadReclassifyErrorLog(name: string): Promise<string> {
    const res = await fetch(
      `/api/movetranscoded/reclassify-error-log?name=${encodeURIComponent(name)}`)
    const data = await readJson<{ content: string }>(res)
    return data.content
  }

  async function loadReclassifyUndo(): Promise<string[]> {
    const res = await fetch('/api/movetranscoded/reclassify-undo')
    const data = await readJson<{ files: string[] }>(res)
    return data.files
  }

  async function loadUndoHistory(): Promise<string[]> {
    const res = await fetch('/api/movetranscoded/undo-history')
    const data = await readJson<{ files: string[] }>(res)
    return data.files
  }

  async function loadMergeReport(): Promise<MoveTranscodedReport> {
    const res = await fetch('/api/movetranscoded/merge-report')
    return readJson<MoveTranscodedReport>(res)
  }

  async function loadCollapseReport(): Promise<MoveTranscodedReport> {
    const res = await fetch('/api/movetranscoded/collapse-report')
    return readJson<MoveTranscodedReport>(res)
  }

  async function loadSingleMovieReport(): Promise<MoveTranscodedReport> {
    const res = await fetch('/api/movetranscoded/single-movie-report')
    return readJson<MoveTranscodedReport>(res)
  }

  async function loadSingleMovieGroups(useLlm = false): Promise<MoveTranscodedSingleMovieGroup[]> {
    const res = await fetch(`/api/movetranscoded/single-movie-dirs${useLlm ? '?llm=1' : ''}`)
    const data = await readJson<{ groups: MoveTranscodedSingleMovieGroup[] }>(res)
    return data.groups
  }

  async function loadConfig(): Promise<MoveTranscodedConfig> {
    const res = await fetch('/api/movetranscoded/config')
    return readJson<MoveTranscodedConfig>(res)
  }

  async function validateConfig(yaml: string): Promise<void> {
    const res = await fetch('/api/movetranscoded/config/validate', { method: 'POST', ...jsonBody({ yaml }) })
    await readJson(res)
  }

  async function saveConfig(yaml: string): Promise<void> {
    const res = await fetch('/api/movetranscoded/config', { method: 'PUT', ...jsonBody({ yaml }) })
    await readJson(res)
  }

  function streamRun(
    runId: number,
    onLine: (line: string) => void,
    onStatus: (state: string, error: string | null) => void,
  ): () => void {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = new WebSocket(`${protocol}//${location.host}/api/movetranscoded/ws/runs/${runId}`)
    ws.onmessage = (event) => {
      const message = JSON.parse(event.data)
      if (message.type === 'log' && typeof message.line === 'string') {
        onLine(message.line)
      } else if (message.type === 'status') {
        onStatus(message.state, message.error ?? null)
        ws.close()
      }
    }
    ws.onerror = () => {
      ws.close()
    }
    return () => ws.close()
  }

  return {
    start,
    cancel,
    retry,
    loadRun,
    loadStatus,
    loadPlan,
    loadPlanFile,
    savePlanFile,
    loadReclassifyReport,
    saveReclassifyApproval,
    loadReclassifyErrorLogs,
    loadReclassifyErrorLog,
    loadReclassifyUndo,
    loadUndoHistory,
    loadMergeReport,
    loadCollapseReport,
    loadSingleMovieReport,
    loadSingleMovieGroups,
    loadConfig,
    validateConfig,
    saveConfig,
    streamRun,
  }
}
