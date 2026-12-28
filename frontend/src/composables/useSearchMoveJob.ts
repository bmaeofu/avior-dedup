import { ref, computed, onMounted, onUnmounted } from 'vue'
import type { ProgressSnapshot, SearchMoveRequest, SearchMoveResult, SearchMoveJobStatus } from '../types'

const STORAGE_KEY = 'avior-searchmove-job-id'
const WS_RECONNECT_DELAY_MS = 1000

export function useSearchMoveJob() {
  const state = ref<'idle' | 'running' | 'completed' | 'failed' | 'cancelled'>('idle')
  const progress = ref<ProgressSnapshot | null>(null)
  const result = ref<SearchMoveResult | null>(null)
  const error = ref<string | null>(null)
  const jobId = ref<string | null>(null)

  const isRunning = computed(() => state.value === 'running')

  let ws: WebSocket | null = null
  let wsRetryTimer: number | null = null

  function clearWsRetry() {
    if (wsRetryTimer !== null) {
      clearTimeout(wsRetryTimer)
      wsRetryTimer = null
    }
  }

  function closeWs() {
    if (ws) {
      // detach the handlers first: a deliberate close must not look like a
      // dropped socket and must not schedule a reconnect
      ws.onclose = null
      ws.onerror = null
      ws.close()
      ws = null
    }
  }

  function onTerminal() {
    clearWsRetry()
    closeWs()
    sessionStorage.removeItem(STORAGE_KEY)
  }

  function applyStatus(data: SearchMoveJobStatus) {
    state.value = data.state
    if (data.progress) progress.value = data.progress
    result.value = data.result ?? null
    error.value = data.error ?? null
    if (data.state !== 'running') {
      onTerminal()
    }
  }

  /** Fallback for a dropped WebSocket: one status fetch. */
  async function pollOnce(id: string) {
    try {
      const resp = await fetch(`/api/searchmove/jobs/${id}`)
      if (!resp.ok) return
      applyStatus(await resp.json())
    } catch {
      // transient network error — the reconnect keeps trying
    }
  }

  function connectWs(id: string) {
    closeWs()
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    ws = new WebSocket(`${protocol}//${location.host}/api/searchmove/ws/jobs/${id}`)

    ws.onmessage = (event) => {
      const data = JSON.parse(event.data)
      // JobStatus message (final): has 'state' field
      if (data.state) {
        applyStatus(data)
      // ProgressSnapshot message (interim): has 'phase' field
      } else if (data.phase !== undefined) {
        progress.value = data
      }
    }

    ws.onerror = () => {
      // the close handler decides whether this needs a reconnect
    }

    ws.onclose = () => {
      ws = null
      if (state.value === 'running') {
        // dropped socket while the job may still run: reconnect, and poll
        // once so a finished job is not missed while the socket is down
        clearWsRetry()
        wsRetryTimer = window.setTimeout(() => {
          wsRetryTimer = null
          if (state.value === 'running') {
            void pollOnce(id)
            connectWs(id)
          }
        }, WS_RECONNECT_DELAY_MS)
      }
    }
  }

  let starting = false

  async function start(req: SearchMoveRequest) {
    // the form stays visible until the server answers: ignore a double click
    if (starting) return
    starting = true
    try {
      const resp = await fetch('/api/searchmove/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(req),
      })
      if (!resp.ok) {
        state.value = 'failed'
        error.value = `Failed to start job: ${resp.statusText}`
        return
      }
      const body = await resp.json()
      jobId.value = body.job_id
      sessionStorage.setItem(STORAGE_KEY, body.job_id)
      state.value = 'running'
      progress.value = null
      result.value = null
      error.value = null
      connectWs(body.job_id)
    } catch (exc) {
      state.value = 'failed'
      error.value = exc instanceof Error ? exc.message : 'Failed to start job'
    } finally {
      starting = false
    }
  }

  async function cancel() {
    if (!jobId.value) return
    await fetch(`/api/searchmove/jobs/${jobId.value}`, { method: 'DELETE' })
  }

  function reset() {
    state.value = 'idle'
    progress.value = null
    result.value = null
    error.value = null
    jobId.value = null
    sessionStorage.removeItem(STORAGE_KEY)
    clearWsRetry()
    closeWs()
  }

  async function resumeIfNeeded() {
    const savedId = sessionStorage.getItem(STORAGE_KEY)
    if (!savedId) return

    try {
      const resp = await fetch(`/api/searchmove/jobs/${savedId}`)
      if (!resp.ok) {
        sessionStorage.removeItem(STORAGE_KEY)
        return
      }
      const data: SearchMoveJobStatus = await resp.json()
      jobId.value = savedId

      if (data.state === 'running') {
        state.value = 'running'
        progress.value = data.progress
        connectWs(savedId)
      } else {
        applyStatus(data)
      }
    } catch {
      sessionStorage.removeItem(STORAGE_KEY)
    }
  }

  onMounted(resumeIfNeeded)
  onUnmounted(() => {
    clearWsRetry()
    closeWs()
  })

  return { state, progress, result, error, jobId, isRunning, start, cancel, reset }
}
