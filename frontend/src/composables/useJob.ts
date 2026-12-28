import { ref, computed, onMounted, onUnmounted } from 'vue'
import type { JobRequest, JobResult, JobStatus, ProgressSnapshot } from '../types'

const STORAGE_KEY = 'avior-dedup-job-id'

const WS_RECONNECT_DELAY_MS = 1000
const RUNNING_STATES = ['pending', 'scanning', 'planning', 'executing', 'running']
const JOB_UNKNOWN_MESSAGE =
  'Der Job ist auf dem Server nicht mehr bekannt. Das Ergebnis steht ggf. in der History.'

export function useJob() {
  const jobId = ref<string | null>(null)
  const state = ref<string>('idle')
  const progress = ref<ProgressSnapshot | null>(null)
  const result = ref<JobResult | null>(null)
  const error = ref<string | null>(null)
  /** The job is assumed to be running, but its progress stream is down. */
  const reconnecting = ref(false)

  let ws: WebSocket | null = null
  let retryTimer: number | null = null
  // bumped whenever the current job is dropped; late answers compare against it
  let generation = 0

  const isRunning = computed(() => RUNNING_STATES.includes(state.value))

  function closeWebSocket() {
    if (!ws) return
    // detach first: a deliberate close must not look like a dropped socket
    ws.onopen = null
    ws.onmessage = null
    ws.onclose = null
    ws.close()
    ws = null
  }

  function disconnect() {
    generation++
    if (retryTimer !== null) window.clearTimeout(retryTimer)
    retryTimer = null
    reconnecting.value = false
    closeWebSocket()
  }

  function applyStatus(status: Partial<JobStatus>) {
    if (status.state) state.value = status.state
    if (status.progress) progress.value = status.progress
    if (status.result) result.value = status.result
    if (status.error) error.value = status.error
    if (!isRunning.value) {
      disconnect()
      sessionStorage.removeItem(STORAGE_KEY)
    }
  }

  function connectWebSocket(id: string) {
    closeWebSocket()
    const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
    ws = new WebSocket(`${protocol}//${location.host}/api/ws/jobs/${id}`)

    ws.onopen = () => {
      reconnecting.value = false
    }

    ws.onmessage = (event) => {
      const msg = JSON.parse(event.data)
      if (msg.state) {
        applyStatus(msg)
      } else if (msg.phase !== undefined) {
        progress.value = msg
        state.value = msg.phase || state.value
      }
    }

    // an error is always followed by a close, so this covers both
    ws.onclose = () => {
      ws = null
      if (isRunning.value) scheduleRetry(id)
    }
  }

  function scheduleRetry(id: string) {
    if (retryTimer !== null) return
    reconnecting.value = true
    retryTimer = window.setTimeout(() => {
      retryTimer = null
      void syncWithServer(id, false)
    }, WS_RECONNECT_DELAY_MS)
  }

  /**
   * Ask the server for the real state, then follow the job if it still runs.
   * The HTTP answer decides: an unknown job is rejected before the WebSocket
   * handshake, so its close code never reaches the browser.
   */
  async function syncWithServer(id: string, onPageLoad: boolean) {
    const current = generation
    let status: JobStatus
    try {
      const res = await fetch(`/api/jobs/${id}`)
      if (current !== generation) return
      if (res.status === 404) {
        disconnect()
        sessionStorage.removeItem(STORAGE_KEY)
        // a job remembered from an earlier visit is simply over: show the form
        state.value = onPageLoad ? 'idle' : 'failed'
        error.value = onPageLoad ? null : JOB_UNKNOWN_MESSAGE
        return
      }
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      status = await res.json()
    } catch {
      if (current !== generation) return
      // the server is unreachable, which says nothing about the job
      if (!isRunning.value) state.value = 'pending'
      scheduleRetry(id)
      return
    }
    if (current !== generation) return
    applyStatus(status)
    if (isRunning.value) connectWebSocket(id)
  }

  onMounted(() => {
    const savedId = sessionStorage.getItem(STORAGE_KEY)
    if (savedId) {
      jobId.value = savedId
      void syncWithServer(savedId, true)
    }
  })

  async function startJob(request: JobRequest) {
    disconnect()
    state.value = 'pending'
    progress.value = null
    result.value = null
    error.value = null
    const current = generation

    try {
      const res = await fetch('/api/jobs', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(request),
      })
      if (!res.ok) {
        const body = await res.json().catch(() => ({}))
        throw new Error(body.detail || `HTTP ${res.status}`)
      }
      const data = await res.json()
      jobId.value = data.job_id
      sessionStorage.setItem(STORAGE_KEY, data.job_id)
      // the page may have been left while the request was on its way
      if (current === generation) connectWebSocket(data.job_id)
    } catch (e: any) {
      state.value = 'failed'
      error.value = e.message
    }
  }

  async function cancelJob() {
    if (!jobId.value) return
    try {
      await fetch(`/api/jobs/${jobId.value}`, { method: 'DELETE' })
    } catch {
      // best effort
    }
  }

  function reset() {
    disconnect()
    sessionStorage.removeItem(STORAGE_KEY)
    jobId.value = null
    state.value = 'idle'
    progress.value = null
    result.value = null
    error.value = null
  }

  onUnmounted(disconnect)

  return {
    jobId, state, progress, result, error, isRunning, reconnecting,
    startJob, cancelJob, reset,
  }
}
