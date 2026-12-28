import { expect, it } from 'vitest'
import { useConfirm } from './useConfirm'

const options = (title: string) => ({ title, confirmLabel: 'OK' })

it('ignores a second answer to the same question', async () => {
  const { current, confirm, settle } = useConfirm()
  const answer = confirm(options('a'))
  settle(true)
  settle(false)
  expect(await answer).toBe(true)
  expect(current.value).toBeNull()
})

it('answers an open question with no when a new one replaces it', async () => {
  const { current, confirm, settle } = useConfirm()
  const first = confirm(options('a'))
  const second = confirm(options('b'))
  expect(await first).toBe(false)
  expect(current.value!.title).toBe('b')
  settle(true)
  expect(await second).toBe(true)
})
