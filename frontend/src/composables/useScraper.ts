import { jsonBody, readJson } from '../lib/api'
import type { ScraperInfo, ScraperRequest, SourceDir } from '../types'

export function useScraper() {
  async function start(req: ScraperRequest): Promise<string> {
    const res = await fetch('/api/scraper/jobs', { method: 'POST', ...jsonBody(req) })
    const data = await readJson<{ job_id: string }>(res)
    return data.job_id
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
    const res = await fetch('/api/scraper/source-dirs', { method: 'POST', ...jsonBody({ path }) })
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
    const res = await fetch('/api/scraper/genres', { method: 'PUT', ...jsonBody({ genres }) })
    if (!res.ok) await readJson(res)
  }

  async function loadIgnoredDirs(): Promise<string[]> {
    const res = await fetch('/api/scraper/ignored-dirs')
    const data = await readJson<{ dirs: string[] }>(res)
    return data.dirs
  }

  async function saveIgnoredDirs(dirs: string[]): Promise<void> {
    const res = await fetch('/api/scraper/ignored-dirs', { method: 'PUT', ...jsonBody({ dirs }) })
    if (!res.ok) await readJson(res)
  }

  return {
    start,
    loadInfo,
    loadSourceDirs,
    saveSourceDir,
    deleteSourceDir,
    loadGenres,
    saveGenres,
    loadIgnoredDirs,
    saveIgnoredDirs,
  }
}
