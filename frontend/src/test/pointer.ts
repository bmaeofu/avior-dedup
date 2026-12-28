import { flushPromises, type DOMWrapper } from '@vue/test-utils'

/**
 * Click like a real pointer: pressing the button takes the focus from the
 * field first. `whilePressed` runs before the release, when nothing may have
 * moved yet – otherwise a browser would not fire the click.
 */
export async function pressFrom(
  field: DOMWrapper<Element>, button: DOMWrapper<Element>, whilePressed: () => void = () => {},
) {
  await button.trigger('mousedown')
  await field.trigger('blur')
  await flushPromises()
  whilePressed()
  await button.trigger('mouseup')
  await button.trigger('click')
  await flushPromises()
}
