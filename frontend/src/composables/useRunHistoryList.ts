import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { readJson } from '../lib/api'
import type { RunHistoryEntry } from '../types'

const POLL_INTERVAL_MS = 5000

/**
 * One run-history list implementation for every module (scraper, add_rating,
 * move_transcoded): loads `/api/history?module=<module>`, polls ONLY while a
 * run is active, guards against overlapping loads and shows a loading state
 * on manual refresh.
 */
export function useRunHistoryList(module: string) {
  const runs = ref<RunHistoryEntry[]>([])
  const loading = ref(true)
  const error = ref<string | null>(null)
  let timer: number | null = null
  let loadInFlight = false
  // answers requested before the history was cleared are outdated
  let epoch = 0

  async function load(manual = false) {
    // a slow response must not pile up overlapping loads
    if (loadInFlight) return
    loadInFlight = true
    if (manual) loading.value = true
    error.value = null
    const current = epoch
    try {
      const res = await fetch(`/api/history?module=${module}`)
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      const data: { runs: RunHistoryEntry[] } = await res.json()
      if (current === epoch) runs.value = data.runs
    } catch (e) {
      if (current !== epoch) return
      error.value = e instanceof Error ? e.message : 'Läufe konnten nicht geladen werden.'
    } finally {
      if (current === epoch) {
        loadInFlight = false
        loading.value = false
      }
    }
  }

  function refresh() {
    void load(true)
  }

  /** Remove finished runs on the server and from the list; throws on failure. */
  async function clear() {
    const res = await fetch(`/api/history?module=${module}`, { method: 'DELETE' })
    if (!res.ok) await readJson(res)
    epoch++
    loadInFlight = false
    runs.value = runs.value.filter((run) => run.status === 'running')
    await load(true)
  }

  const hasActiveRun = computed(() => runs.value.some((run) => run.status === 'running'))

  function syncPolling() {
    // poll only while a run is active — an idle list needs no traffic
    if (hasActiveRun.value && timer === null) {
      timer = window.setInterval(() => {
        void load()
      }, POLL_INTERVAL_MS)
    } else if (!hasActiveRun.value && timer !== null) {
      window.clearInterval(timer)
      timer = null
    }
  }

  watch(hasActiveRun, syncPolling)

  onMounted(() => {
    void load(true)
    syncPolling()
  })

  onUnmounted(() => {
    if (timer !== null) window.clearInterval(timer)
  })

  return { runs, loading, error, hasActiveRun, refresh, clear }
}
