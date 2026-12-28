import { afterEach, expect, it, vi } from 'vitest'
import { createApp } from 'vue'
import type { SearchMoveRequest } from '../types'
import { useSearchMoveJob } from './useSearchMoveJob'

afterEach(() => vi.unstubAllGlobals())

it('starts one job when start is clicked twice', () => {
  const fetchMock = vi.fn(() => new Promise<Response>(() => {}))
  vi.stubGlobal('fetch', fetchMock)
  let job!: ReturnType<typeof useSearchMoveJob>
  const app = createApp({ setup() { job = useSearchMoveJob(); return () => null } })
  app.mount(document.createElement('div'))

  void job.start({} as SearchMoveRequest)
  void job.start({} as SearchMoveRequest)

  expect(fetchMock).toHaveBeenCalledTimes(1)
  app.unmount()
})
