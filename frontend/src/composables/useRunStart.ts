import { onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import type { HistoryModule } from '../lib/confirmRules'
import { runPath } from '../lib/modules'
import { useModuleRuns } from './useModuleRuns'

/** Start a run from a form and open its page; entries stay when that fails. */
export function useRunStart(module: HistoryModule) {
  const { t } = useI18n()
  const router = useRouter()
  const { start } = useModuleRuns(module)
  const starting = ref(false)
  const error = ref<string | null>(null)

  // an answer that arrives after the form was left must not navigate
  let left = false
  onUnmounted(() => { left = true })

  async function submit(request: object, mode?: string, about?: object) {
    if (starting.value) return
    starting.value = true
    error.value = null
    try {
      const runId = await start(request, mode, about)
      if (runId !== null && !left) await router.push(runPath(module, runId))
    } catch (e) {
      error.value = t('form.startFailed', { reason: e instanceof Error ? e.message : String(e) })
    } finally {
      starting.value = false
    }
  }

  return { starting, error, submit }
}
