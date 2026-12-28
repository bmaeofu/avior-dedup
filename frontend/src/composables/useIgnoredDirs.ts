import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'

/**
 * Directories a run skips. They belong to every run, so a form waits for them
 * and says when they cannot be read. All of them are selected at first:
 * entries that do not exist are harmless.
 */
export function useIgnoredDirs(fetchDirs: () => Promise<unknown>) {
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
      selected.value = [...dirs]
    } catch (e) {
      error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
        + ' ' + t('form.nothingIgnored')
    } finally {
      loading.value = false
    }
  }
  onMounted(load)

  return { available, selected, loading, error, load }
}
