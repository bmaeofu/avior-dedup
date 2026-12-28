import { ref, watch, type Ref } from 'vue'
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
  let generation = 0

  watch(runId, (id, _, onCleanup) => {
    run.value = null
    lines.value = []
    error.value = null
    if (!Number.isInteger(id) || id < 1) {
      error.value = 'Ungültige Lauf-ID.'
      return
    }

    const current = ++generation
    let timer: number | undefined
    let closeStream: (() => void) | undefined
    onCleanup(() => {
      generation++
      window.clearTimeout(timer)
      closeStream?.()
    })

    function scheduleRecovery() {
      if (current !== generation || run.value?.status !== 'running' || timer !== undefined) return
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
        if (phase === 'recovery') scheduleRecovery()
        if (phase === 'initial') {
          error.value = e instanceof Error ? e.message : 'Lauf konnte nicht geladen werden.'
        }
        return
      }
      if (current !== generation) return
      // History can lag the terminal event. Never roll back the streamed result.
      if (phase === 'final' && data.run.status !== run.value?.status) return
      run.value = data.run
      lines.value = data.lines
      if (data.run.status !== 'running') return

      closeStream = streamRun(
        id,
        (line) => {
          if (current === generation) lines.value.push(line)
        },
        (state, message) => {
          if (current !== generation || !run.value) return
          run.value.status = state
          if (message) error.value = message
          void load('final')
        },
        () => {
          if (current === generation) lines.value = []
        },
        scheduleRecovery,
      )
    }

    void load('initial')
  }, { immediate: true })

  return { run, lines, error }
}
