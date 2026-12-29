import { jsonBody, readJson } from '../lib/api'
import type {
  ReclassifyErrorLog,
  ReclassifyReportResponse,
  MoveTranscodedConfig,
  MoveTranscodedReport,
  MoveTranscodedSingleMovieGroup,
  MoveTranscodedStatus,
} from '../types'

export function useMoveTranscoded() {
  async function loadStatus(): Promise<MoveTranscodedStatus> {
    const res = await fetch('/api/movetranscoded/status')
    return readJson<MoveTranscodedStatus>(res)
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

  async function clearAuditCache(): Promise<number> {
    const res = await fetch('/api/movetranscoded/reclassify-cache', { method: 'DELETE' })
    const data = await readJson<{ deleted: number }>(res)
    return data.deleted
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

  return {
    loadStatus,
    loadPlanFile,
    savePlanFile,
    clearAuditCache,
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
  }
}
