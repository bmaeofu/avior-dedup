import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import LlmBudgetsDialog from './LlmBudgetsDialog.vue'

const endpoint = 'GET /api/llm/budgets'
const budget = {
  role: 'primary', model: 'example-model', api: 'gemini', key_index: 0,
  rpm: 10, requests_minute: 3, tpm: 10000, tokens_minute: 1300,
  rpd: 100, requests_day: 103, cooldown_seconds: 0,
}
const empty = { budgets: [], errors: [] }
let wrapper: VueWrapper

async function click(label: string) {
  const button = document.querySelector<HTMLButtonElement>(`button[aria-label="${label}"]`)
  expect(button).toBeTruthy()
  button!.click()
  await flushPromises()
}

beforeEach(() => {
  setLocale('en')
  vi.useFakeTimers()
})
afterEach(() => {
  wrapper.unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('shows remaining local limits per key, including exhausted and unlimited quotas', async () => {
  mockFetch({ [endpoint]: { errors: [], budgets: [budget,
    { ...budget, key_index: 1, rpm: null, cooldown_seconds: 4.3 },
  ] } })
  wrapper = (await mountApp(LlmBudgetsDialog)).wrapper
  await click('LLM budgets')
  const rows = document.querySelectorAll('[role="dialog"] section')
  expect(rows).toHaveLength(2)
  for (const label of ['example-model', 'Primary', 'gemini', 'Key 0', '7 / 10', '8,700 / 10,000', '0 / 100']) {
    expect(rows[0].textContent).toContain(label)
  }
  expect(rows[1].textContent).toContain('Key 1')
  expect(rows[1].textContent).toContain('Unlimited')
  expect(rows[1].textContent).toContain('Cooldown: 5 s')
})

it('polls only when open and stops on close and unmount', async () => {
  const api = mockFetch({ [endpoint]: empty })
  const app = await mountApp(LlmBudgetsDialog)
  wrapper = app.wrapper
  expect(api.calls).toHaveLength(0)
  await click('LLM budgets')
  expect(document.body.textContent).toContain('No LLM models configured')
  api.answers[endpoint] = { budgets: [budget], errors: [] }
  await vi.advanceTimersByTimeAsync(5000)
  expect(document.body.textContent).toContain('example-model')
  await click('Close')
  await vi.advanceTimersByTimeAsync(15000)
  expect(api.calls).toHaveLength(2)
  await click('LLM budgets')
  wrapper.unmount()
  await vi.advanceTimersByTimeAsync(15000)
  expect(api.calls).toHaveLength(3)
})

it('does not overlap slow requests or let an old response replace a reopened dialog', async () => {
  let finish!: (value: unknown) => void
  const pending = new Promise((resolve) => { finish = resolve })
  const api = mockFetch({ [endpoint]: () => pending })
  wrapper = (await mountApp(LlmBudgetsDialog)).wrapper
  await click('LLM budgets')
  await vi.advanceTimersByTimeAsync(10000)
  expect(api.calls).toHaveLength(1)
  await click('Close')
  api.answers[endpoint] = { budgets: [budget], errors: [] }
  await click('LLM budgets')
  finish(empty)
  await flushPromises()
  expect(document.body.textContent).toContain('example-model')
  await vi.advanceTimersByTimeAsync(5000)
  expect(api.calls).toHaveLength(3)
})

it('retries failures in German and keeps usable rows on partial errors without exposing diagnostics', async () => {
  setLocale('de')
  const api = mockFetch({ [endpoint]: 503 })
  wrapper = (await mountApp(LlmBudgetsDialog)).wrapper
  await click('LLM-Budgets')
  expect(document.body.textContent).toContain('Budgets konnten nicht geladen werden')
  api.answers[endpoint] = { budgets: [budget], errors: ['sensitive diagnostic'] }
  await click('Erneut laden')
  expect(document.body.textContent).toContain('Schlüssel 0')
  expect(document.body.textContent).toContain('Einige Budgets fehlen')
  expect(document.body.textContent).not.toContain('sensitive diagnostic')
  expect(document.body.textContent).toContain('8.700 / 10.000')
})
