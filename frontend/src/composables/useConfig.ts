import { ref } from 'vue'

export function useConfig(name: string) {
  const data = ref<unknown>(null)
  const loading = ref(false)
  const saving = ref(false)
  const error = ref<string | null>(null)
  const saved = ref(false)
  /** True once the stored content was read; saving before would replace it blindly. */
  const loaded = ref(false)

  async function load() {
    loading.value = true
    error.value = null
    try {
      const res = await fetch(`/api/config/${name}`)
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      data.value = await res.json()
      loaded.value = true
    } catch (e: unknown) {
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      loading.value = false
    }
  }

  async function save(content: unknown) {
    // a save in flight must not be started twice
    if (saving.value || !loaded.value) return
    saving.value = true
    error.value = null
    saved.value = false
    // the editor may change its working copy while the request is on its way
    const snapshot = JSON.parse(JSON.stringify(content))
    try {
      const res = await fetch(`/api/config/${name}`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ content: snapshot }),
      })
      if (!res.ok) throw new Error(`HTTP ${res.status}`)
      // data always mirrors the stored content, so edits compare against it
      data.value = snapshot
      saved.value = true
      setTimeout(() => { saved.value = false }, 3000)
    } catch (e: unknown) {
      error.value = e instanceof Error ? e.message : String(e)
    } finally {
      saving.value = false
    }
  }

  return { data, loading, saving, error, saved, loaded, load, save }
}
