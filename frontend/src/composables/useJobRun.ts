import { ref, watch, type Ref } from 'vue'
import { ApiError, readJson } from '../lib/api'
import { MODULE_PATHS } from '../lib/modules'
import type { ProgressSnapshot, RunHistoryEntry } from '../types'

const RETRY_DELAY_MS = 1000
/** How often the history is asked again after a run has ended. */
const MAX_CATCH_UPS = 5

interface JobMessage<R> {
  state: string
  progress?: ProgressSnapshot | null
  result?: R | null
  error?: string | null
}

/**
 * Follow a run whose job lives in the server process (dedup, Search & Move).
 * The run number is the only identity; the history says which job belongs to
 * it and decides after every interruption.
 */
export function useJobRun<R>(module: 'dedup' | 'searchmove', runId: Readonly<Ref<number>>) {
  const api = MODULE_PATHS[module].api
  const run = ref<RunHistoryEntry | null>(null)
  const progress = ref<ProgressSnapshot | null>(null)
  /** Full result; null when the server no longer has the job. */
  const result = ref(null) as Ref<R | null>
  /** The full result is on its way. */
  const loadingResult = ref(false)
  /** The run could not be loaded. */
  const error = ref<string | null>(null)
  const notFound = ref(false)
  /** The run is assumed to be running, but its progress stream is down. */
  const reconnecting = ref(false)
  let jobId: string | null = null

  const loadEntry = async (id: number) =>
    readJson<{ run: RunHistoryEntry; job_id: string | null }>(await fetch(`/api/history/${id}`))
  const loadJob = async (job: string) =>
    readJson<JobMessage<R>>(await fetch(`${api}/jobs/${job}`))

  watch(runId, (id, _, onCleanup) => {
    run.value = null
    progress.value = null
    result.value = null
    loadingResult.value = false
    error.value = null
    notFound.value = false
    reconnecting.value = false
    jobId = null
    if (!Number.isInteger(id) || id < 1) {
      notFound.value = true
      return
    }

    let active = true
    // the job has reported its end; the history may still say "running"
    let ended = false
    let catchUps = 0
    let timer: number | undefined
    let socket: WebSocket | null = null

    function closeSocket() {
      if (!socket) return
      // detach first: a deliberate close must not look like a dropped socket
      socket.onopen = null
      socket.onmessage = null
      socket.onclose = null
      socket.close()
      socket = null
    }
    onCleanup(() => {
      active = false
      window.clearTimeout(timer)
      closeSocket()
    })

    function syncLater() {
      window.clearTimeout(timer)
      timer = window.setTimeout(() => void sync(), RETRY_DELAY_MS)
    }

    function interrupted() {
      reconnecting.value = true
      syncLater()
    }

    function applyEnd(message: JobMessage<R>) {
      if (!run.value) return
      ended = true
      reconnecting.value = false
      closeSocket()
      if (message.progress) progress.value = message.progress
      if (message.result) result.value = message.result
      run.value = {
        ...run.value,
        status: message.state,
        summary: message.error ? { ...run.value.summary, error: message.error } : run.value.summary,
      }
    }

    function connect(job: string) {
      closeSocket()
      const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
      socket = new WebSocket(`${protocol}//${location.host}${api}/ws/jobs/${job}`)
      socket.onopen = () => { reconnecting.value = false }
      socket.onmessage = (event) => {
        const message = JSON.parse(event.data)
        if (message.state) {
          applyEnd(message)
          // the history has the end time and the stored summary
          void sync()
        } else if (message.phase !== undefined) {
          progress.value = message
        }
      }
      // an error is always followed by a close, so this covers both
      socket.onclose = () => {
        socket = null
        interrupted()
      }
    }

    async function sync() {
      let entry
      try {
        entry = await loadEntry(id)
      } catch (e) {
        if (!active) return
        if (e instanceof ApiError && e.status === 404) {
          run.value = null
          notFound.value = true
          reconnecting.value = false
        } else if (!run.value) {
          error.value = e instanceof Error ? e.message : String(e)
          // a restarting server or proxy; the page has no other way to recover
          if (!(e instanceof ApiError) || e.status >= 500) syncLater()
        } else if (!ended) {
          // the server is unreachable, which says nothing about the run
          interrupted()
        } else if (catchUps++ < MAX_CATCH_UPS) {
          syncLater()
        }
        return
      }
      if (!active) return
      error.value = null
      if (entry.run.module !== module) {
        notFound.value = true
        return
      }
      jobId = entry.job_id

      if (entry.run.status !== 'running') {
        loadingResult.value = !!jobId && !result.value
        run.value = entry.run
        reconnecting.value = false
        if (jobId && !result.value) {
          try {
            const job = await loadJob(jobId)
            if (!active) return
            result.value = job.result ?? null
            progress.value = job.progress ?? progress.value
          } catch {
            // the stored summary still says what happened
          }
          if (active) loadingResult.value = false
        }
        return
      }
      if (ended) {
        if (catchUps++ < MAX_CATCH_UPS) syncLater()
        return
      }

      run.value = entry.run
      if (!jobId) {
        interrupted()
        return
      }
      try {
        const job = await loadJob(jobId)
        if (!active) return
        if (job.state !== 'running') {
          applyEnd(job)
          syncLater()
          return
        }
        if (job.progress) progress.value = job.progress
        connect(jobId)
      } catch {
        if (active) interrupted()
      }
    }

    void sync()
  }, { immediate: true })

  /** Ask the job to stop; throws when the server did not accept that. */
  async function cancel(): Promise<void> {
    const job = jobId ?? (await loadEntry(runId.value)).job_id
    if (!job) throw new Error('HTTP 404')
    await readJson(await fetch(`${api}/jobs/${job}`, { method: 'DELETE' }))
  }

  return { run, progress, result, loadingResult, error, notFound, reconnecting, cancel }
}
