export interface ModuleItem {
  /** Key in the locale files. */
  titleKey: string
  to: string
  icon?: string
}

export interface ModuleInfo {
  /** Module names are the same in every language. */
  label: string
  subtitleKey: string
  icon: string
  items: ModuleItem[]
}

/** One entry per module; the drawer, the breadcrumb and the tabs all read this. */
export const MODULES: Record<string, ModuleInfo> = {
  dedup: {
    label: 'Dedup',
    subtitleKey: 'subtitle.dedup',
    icon: 'mdi-magnify-scan',
    items: [
      { titleKey: 'nav.newRun', to: '/', icon: 'mdi-magnify-scan' },
      { titleKey: 'nav.runs', to: '/runs', icon: 'mdi-format-list-bulleted' },
      { titleKey: 'nav.settings', to: '/config', icon: 'mdi-cog' },
    ],
  },
  searchmove: {
    label: 'Search & Move',
    subtitleKey: 'subtitle.searchmove',
    icon: 'mdi-file-search',
    items: [
      { titleKey: 'nav.newRun', to: '/searchmove', icon: 'mdi-file-search' },
      { titleKey: 'nav.runs', to: '/searchmove/runs', icon: 'mdi-format-list-bulleted' },
      { titleKey: 'nav.settings', to: '/searchmove/config', icon: 'mdi-cog' },
    ],
  },
  addrating: {
    label: 'Add Rating',
    subtitleKey: 'subtitle.addrating',
    icon: 'mdi-star-plus',
    items: [
      { titleKey: 'nav.newRun', to: '/addrating', icon: 'mdi-star-plus' },
      { titleKey: 'nav.runs', to: '/addrating/runs', icon: 'mdi-format-list-bulleted' },
    ],
  },
  scraper: {
    label: 'Scraper',
    subtitleKey: 'subtitle.scraper',
    icon: 'mdi-file-document-plus',
    items: [
      { titleKey: 'nav.newRun', to: '/scraper', icon: 'mdi-file-document-plus' },
      { titleKey: 'nav.runs', to: '/scraper/runs', icon: 'mdi-format-list-bulleted' },
      { titleKey: 'nav.results', to: '/scraper/results', icon: 'mdi-format-list-checks' },
      { titleKey: 'nav.genres', to: '/scraper/genres', icon: 'mdi-tag-multiple' },
      { titleKey: 'nav.ignoredDirs', to: '/scraper/ignored-dirs', icon: 'mdi-folder-remove' },
    ],
  },
  movetranscoded: {
    label: 'Move Transcoded',
    subtitleKey: 'subtitle.movetranscoded',
    icon: 'mdi-swap-horizontal',
    items: [
      { titleKey: 'nav.newRun', to: '/movetranscoded', icon: 'mdi-swap-horizontal' },
      { titleKey: 'nav.runs', to: '/movetranscoded/runs', icon: 'mdi-format-list-bulleted' },
      { titleKey: 'nav.plan', to: '/movetranscoded/plan', icon: 'mdi-file-tree' },
      { titleKey: 'nav.duplicates', to: '/movetranscoded/duplicates', icon: 'mdi-folder-multiple' },
      { titleKey: 'nav.audit', to: '/movetranscoded/audit', icon: 'mdi-clipboard-check' },
      { titleKey: 'nav.settings', to: '/movetranscoded/config', icon: 'mdi-cog' },
    ],
  },
}
