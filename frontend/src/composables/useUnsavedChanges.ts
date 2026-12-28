import { onMounted, onUnmounted, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { onBeforeRouteLeave } from 'vue-router'
import { useConfirm } from './useConfirm'

// Several parts of a page may guard the same navigation; one yes is enough.
// Every navigation attempt has its own target object.
const agreed = new WeakSet<object>()

/** Ask before a page with unsaved edits is left; the browser warns on close. */
export function useUnsavedChanges(dirty: Readonly<Ref<boolean>>) {
  const { t } = useI18n()
  const { confirm } = useConfirm()

  onBeforeRouteLeave(async (to) => {
    if (!dirty.value || agreed.has(to)) return true
    const ok = await confirm({
      title: t('confirm.discard.title'),
      text: t('confirm.discard.textLeave'),
      confirmLabel: t('confirm.discard.label'),
    })
    if (ok) agreed.add(to)
    return ok
  })

  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (dirty.value) event.preventDefault()
  }
  onMounted(() => window.addEventListener('beforeunload', onBeforeUnload))
  onUnmounted(() => window.removeEventListener('beforeunload', onBeforeUnload))
}
