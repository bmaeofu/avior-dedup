import { ref, watch, type Ref } from 'vue'
import { ApiError } from '../lib/api'
import type { RunHistoryEntry } from '../types'

export function useRunDetailStream(
  runId: Readonly<Ref<number>>,
  loadRun: (id: number) => Promise<{ run: RunHistoryEntry; lines: string[] }>,
  streamRun: (
    id: number,
    onLine: (line: string) => void,
    onStatus: (state: string, error: string | null) => void,
    onReplay: () => void,
    onDisconnect: () => void,
  ) => () => void,
) {
  const run = ref<RunHistoryEntry | null>(null)
  const lines = ref<string[]>([])
  const error = ref<string | null>(null)
  /** The run does not exist (any more). */
  const notFound = ref(false)
  /** The run is assumed to be running, but its output stream is down. */
  const reconnecting = ref(false)
  let generation = 0

  watch(runId, (id, _, onCleanup) => {
    run.value = null
    lines.value = []
    error.value = null
    notFound.value = false
    reconnecting.value = false
    if (!Number.isInteger(id) || id < 1) {
      notFound.value = true
      return
    }

    const current = ++generation
    let timer: number | undefined
    let closeStream: (() => void) | undefined
    // a (re)connected stream repeats the log from its start; the lines shown
    // so far stay in place until the repetition has caught up with them
    let replay: string[] | null = null
    onCleanup(() => {
      generation++
      window.clearTimeout(timer)
      closeStream?.()
    })

    function scheduleRecovery() {
      if (current !== generation || run.value?.status !== 'running' || timer !== undefined) return
      reconnecting.value = true
      timer = window.setTimeout(() => {
        timer = undefined
        void load('recovery')
      }, 1000)
    }

    async function load(phase: 'initial' | 'recovery' | 'final') {
      let data
      try {
        data = await loadRun(id)
      } catch (e) {
        if (current !== generation) return
        if (phase !== 'final' && e instanceof ApiError && e.status === 404) {
          run.value = null
          notFound.value = true
          reconnecting.value = false
          error.value = e.message
          return
        }
        if (phase === 'recovery') scheduleRecovery()
        if (phase === 'initial') {
          error.value = e instanceof Error ? e.message : String(e)
          // a restarting server or proxy; the page has no other way to recover
          if (!(e instanceof ApiError) || e.status >= 500) {
            timer = window.setTimeout(() => {
              timer = undefined
              void load('initial')
            }, 1000)
          }
        }
        return
      }
      if (current !== generation) return
      // History can lag the terminal event. Never roll back the streamed result.
      if (phase === 'final' && data.run.status !== run.value?.status) return
      if (phase === 'initial') error.value = null
      run.value = data.run
      lines.value = data.lines
      if (data.run.status !== 'running') {
        reconnecting.value = false
        return
      }

      closeStream = streamRun(
        id,
        (line) => {
          if (current !== generation) return
          if (!replay) {
            lines.value.push(line)
            return
          }
          replay.push(line)
          if (replay.length >= lines.value.length) {
            lines.value = replay
            replay = null
          }
        },
        (state, message) => {
          if (current !== generation || !run.value) return
          run.value.status = state
          if (message) error.value = message
          void load('final')
        },
        () => {
          if (current !== generation) return
          reconnecting.value = false
          replay = lines.value.length > 0 ? [] : null
        },
        scheduleRecovery,
      )
    }

    void load('initial')
  }, { immediate: true })

  return { run, lines, error, notFound, reconnecting }
}
