import { flushPromises } from '@vue/test-utils'
import { vi } from 'vitest'

/** Click an entry of the open menu; menus open one frame after the click. */
export async function chooseFromMenu(title: string) {
  const item = await vi.waitFor(() => {
    const found = [...document.body.querySelectorAll<HTMLElement>('.v-overlay--active .v-list-item')]
      .find((entry) => entry.textContent?.trim() === title)
    if (!found) throw new Error(`no menu entry ${title}`)
    return found
  })
  item.click()
  await flushPromises()
}
