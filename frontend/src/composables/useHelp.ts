import { ref } from 'vue'

export interface HelpContent {
  title: string
  text: string
}

/** One shared dialog for every option help button. */
const current = ref<HelpContent | null>(null)

export function useHelp() {
  const openHelp = (title: string, text: string) => {
    current.value = { title, text }
  }
  const closeHelp = () => {
    current.value = null
  }
  return { current, openHelp, closeHelp }
}
