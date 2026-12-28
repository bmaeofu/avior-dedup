import { ref } from 'vue'
import { jsonBody, readJson } from '../lib/api'
import { MODULE_PATHS } from '../lib/modules'
import type { SourceDir } from '../types'

/** Remembered source paths of a CLI module. */
export function useSourceDirs(module: 'add_rating' | 'scraper') {
  const url = `${MODULE_PATHS[module].api}/source-dirs`
  const dirs = ref<SourceDir[]>([])

  async function load(): Promise<void> {
    dirs.value = (await readJson<{ dirs: SourceDir[] }>(await fetch(url))).dirs
  }

  async function add(path: string): Promise<void> {
    await readJson(await fetch(url, { method: 'POST', ...jsonBody({ path }) }))
    await load()
  }

  async function remove(path: string): Promise<void> {
    // ids are positions and may have moved since the list was read
    await load()
    const entry = dirs.value.find((dir) => dir.path === path)
    if (!entry) return
    await readJson(await fetch(`${url}/${entry.id}`, { method: 'DELETE' }))
    await load()
  }

  return { dirs, load, add, remove }
}
