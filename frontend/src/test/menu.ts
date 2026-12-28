import { flushPromises } from '@vue/test-utils'
import { vi } from 'vitest'

/** Click an entry of the open menu; menus open one frame after the click. */
export async function chooseFromMenu(title: string | RegExp) {
  const item = await vi.waitFor(() => {
    const found = [...document.body.querySelectorAll<HTMLElement>('.v-overlay--active .v-list-item')]
      .find((entry) => {
        const text = entry.textContent?.trim() ?? ''
        return typeof title === 'string' ? text === title : title.test(text)
      })
    if (!found) throw new Error(`no menu entry ${title}`)
    return found
  })
  item.click()
  await flushPromises()
}
