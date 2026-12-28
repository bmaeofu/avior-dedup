import { onMounted, onUnmounted, type Ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { onBeforeRouteLeave } from 'vue-router'
import { useConfirm } from './useConfirm'

/** Ask before a page with unsaved edits is left; the browser warns on close. */
export function useUnsavedChanges(dirty: Readonly<Ref<boolean>>) {
  const { t } = useI18n()
  const { confirm } = useConfirm()

  onBeforeRouteLeave(() => !dirty.value || confirm({
    title: t('confirm.discard.title'),
    text: t('confirm.discard.textLeave'),
    confirmLabel: t('confirm.discard.label'),
  }))

  function onBeforeUnload(event: BeforeUnloadEvent) {
    if (dirty.value) event.preventDefault()
  }
  onMounted(() => window.addEventListener('beforeunload', onBeforeUnload))
  onUnmounted(() => window.removeEventListener('beforeunload', onBeforeUnload))
}
