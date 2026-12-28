import { ref, type Ref } from 'vue'
import { i18n } from '../i18n'

/** Content that is stored on the server and edited as a whole. */
export function useStored<T>(io: {
  load: () => Promise<T>
  save: (content: T) => Promise<void>
}) {
  const data = ref(null) as Ref<T | null>
  const loading = ref(false)
  const saving = ref(false)
  const error = ref<string | null>(null)
  const saved = ref(false)
  /** True once the stored content was read; saving before would replace it blindly. */
  const loaded = ref(false)

  function fail(key: string, e: unknown) {
    error.value = i18n.global.t(key, { reason: e instanceof Error ? e.message : String(e) })
  }

  async function load() {
    loading.value = true
    error.value = null
    try {
      data.value = await io.load()
      loaded.value = true
    } catch (e) {
      fail('common.loadFailed', e)
    } finally {
      loading.value = false
    }
  }

  async function save(content: T) {
    // a save in flight must not be started twice
    if (saving.value || !loaded.value) return
    saving.value = true
    error.value = null
    saved.value = false
    // the editor may change its working copy while the request is on its way
    const snapshot: T = JSON.parse(JSON.stringify(content))
    try {
      await io.save(snapshot)
      // data always mirrors the stored content, so edits compare against it
      data.value = snapshot
      saved.value = true
      setTimeout(() => { saved.value = false }, 3000)
    } catch (e) {
      fail('common.saveFailed', e)
    } finally {
      saving.value = false
    }
  }

  return { data, loading, saving, error, saved, loaded, load, save }
}
