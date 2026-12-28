import { readonly, shallowRef } from 'vue'

export interface ConfirmOptions {
  title: string
  text?: string
  details?: { label: string; value: string }[]
  confirmLabel: string
  danger?: boolean
}

// Module-level state: the single ConfirmDialog in App.vue serves every caller.
const current = shallowRef<ConfirmOptions | null>(null)
let resolveCurrent: ((ok: boolean) => void) | null = null

function settle(ok: boolean) {
  const resolve = resolveCurrent
  resolveCurrent = null
  current.value = null
  resolve?.(ok)
}

function confirm(options: ConfirmOptions): Promise<boolean> {
  // a question that gets replaced was never agreed to
  settle(false)
  return new Promise((resolve) => {
    resolveCurrent = resolve
    current.value = options
  })
}

export function useConfirm() {
  return { current: readonly(current), confirm, settle }
}
