import { jsonBody, readJson } from '../lib/api'
import { useStored } from './useStored'

/** One of the dedup / Search & Move config files. */
export function useConfig(name: string) {
  const url = `/api/config/${name}`
  return useStored<unknown>({
    load: async () => readJson(await fetch(url)),
    save: async (content) => {
      await readJson(await fetch(url, { method: 'PUT', ...jsonBody({ content }) }))
    },
  })
}
