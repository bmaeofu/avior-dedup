import type { RunHistoryEntry, ScraperInfo, ScraperRequest, SourceDir } from '../types'

export interface ScraperRunResponse {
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

export function useScraper() {
  async function start(req: ScraperRequest): Promise<string> {
    const res = await fetch('/api/scraper/jobs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(req),
    })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

  async function cancel(runId: number): Promise<void> {
    const res = await fetch(`/api/scraper/runs/${runId}`, { method: 'DELETE' })
    if (!res.ok && res.status !== 204) await readJson(res)
  }

  async function retry(runId: number): Promise<string> {
    const res = await fetch(`/api/history/${runId}/rerun`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({}),
    })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
  }

  async function loadRun(runId: number): Promise<ScraperRunResponse> {
    const res = await fetch(`/api/scraper/runs/${runId}`)
    return readJson<ScraperRunResponse>(res)
  }

  async function loadInfo(): Promise<ScraperInfo> {
    const res = await fetch('/api/scraper/info')
    return readJson<ScraperInfo>(res)
  }

  async function loadSourceDirs(): Promise<SourceDir[]> {
    const res = await fetch('/api/scraper/source-dirs')
    const data = await readJson<{ dirs: SourceDir[] }>(res)
    return data.dirs
  }

  async function saveSourceDir(path: string): Promise<SourceDir> {
    const res = await fetch('/api/scraper/source-dirs', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path }),
    })
    const data = await readJson<{ dir: SourceDir }>(res)
    return data.dir
  }

  async function deleteSourceDir(id: number): Promise<void> {
    const res = await fetch(`/api/scraper/source-dirs/${id}`, { method: 'DELETE' })
    if (!res.ok && res.status !== 204) await readJson(res)
  }

  async function loadGenres(): Promise<string[]> {
    const res = await fetch('/api/scraper/genres')
    const data = await readJson<{ genres: string[] }>(res)
    return data.genres
  }

  async function saveGenres(genres: string[]): Promise<void> {
    const res = await fetch('/api/scraper/genres', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ genres }),
    })
    if (!res.ok) await readJson(res)
  }

  async function loadIgnoredDirs(): Promise<string[]> {
    const res = await fetch('/api/scraper/ignored-dirs')
    const data = await readJson<{ dirs: string[] }>(res)
    return data.dirs
  }

  async function saveIgnoredDirs(dirs: string[]): Promise<void> {
    const res = await fetch('/api/scraper/ignored-dirs', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ dirs }),
    })
    if (!res.ok) await readJson(res)
  }

  function streamRun(
    runId: number,
    onLine: (line: string) => void,
    onStatus: (state: string, error: string | null) => void,
  ): () => void {
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    const ws = new WebSocket(`${protocol}//${location.host}/api/scraper/ws/runs/${runId}`)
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
    loadInfo,
    loadSourceDirs,
    saveSourceDir,
    deleteSourceDir,
    loadGenres,
    saveGenres,
    loadIgnoredDirs,
    saveIgnoredDirs,
    streamRun,
  }
}
