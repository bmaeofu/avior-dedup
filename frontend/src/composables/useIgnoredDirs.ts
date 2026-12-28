import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

/**
 * Directories a run skips. They belong to every run, so a form waits for them
 * and says when they cannot be read. All of them are selected at first:
 * entries that do not exist are harmless. `consequence` says what a run does
 * without the list.
 */
export function useIgnoredDirs(fetchDirs: () => Promise<unknown>, consequence = 'form.nothingIgnored') {
  const { t } = useI18n()
  const available = ref<string[]>([])
  const selected = ref<string[]>([])
  const loading = ref(true)
  const error = ref<string | null>(null)

  async function load() {
    loading.value = true
    error.value = null
    try {
      // an empty config file is read as null
      const dirs = (await fetchDirs()) ?? []
      if (!Array.isArray(dirs)) throw new Error(t('common.badAnswer'))
      available.value = dirs
      // entries typed in while the list was missing stay
      selected.value = [...new Set([...dirs, ...selected.value])]
    } catch (e) {
      error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
        + ' ' + t(consequence)
    } finally {
      loading.value = false
    }
  }
  onMounted(load)

  return { available, selected, loading, error, load }
}
