import { computed, onMounted, ref } from 'vue'
import { useMoveTranscoded } from './useMoveTranscoded'
import { useStored } from './useStored'

/** One editable plan file with its own unsaved text. */
export function usePlanFile(name: 'moveplan' | 'to_be_moved') {
  const { loadPlanFile, savePlanFile } = useMoveTranscoded()
  const stored = useStored<string>({
    load: async () => (await loadPlanFile(name)).replace(/\r\n/g, '\n'),
    save: async (content) => { await savePlanFile(name, content) },
  })
  const text = ref('')
  const dirty = computed(() => stored.loaded.value && text.value !== stored.data.value)

  function discard() {
    text.value = stored.data.value ?? ''
  }
  async function load() {
    await stored.load()
    // a failed reload keeps the edits
    if (!stored.error.value) discard()
  }
  onMounted(load)

  return { ...stored, text, dirty, discard, load, save: () => stored.save(text.value) }
}
