export interface ModuleItem {
  title: string
  to: string
  icon?: string
}

export interface ModuleInfo {
  label: string
  subtitle: string
  icon: string
  items: ModuleItem[]
}

/** One entry per module; the drawer, the breadcrumb and the tabs all read this. */
export const MODULES: Record<string, ModuleInfo> = {
  dedup: {
    label: 'Dedup',
    subtitle: 'Duplikate finden und aufräumen',
    icon: 'mdi-magnify-scan',
    items: [
      { title: 'Scan', to: '/', icon: 'mdi-magnify-scan' },
      { title: 'Settings', to: '/config', icon: 'mdi-cog' },
      { title: 'History', to: '/history', icon: 'mdi-history' },
    ],
  },
  searchmove: {
    label: 'Search & Move',
    subtitle: 'Inhaltsbasierte Dateioperationen',
    icon: 'mdi-file-search',
    items: [
      { title: 'Search', to: '/searchmove', icon: 'mdi-file-search' },
      { title: 'Settings', to: '/searchmove/config', icon: 'mdi-cog' },
      { title: 'History', to: '/searchmove/history', icon: 'mdi-history' },
    ],
  },
  addrating: {
    label: 'Add Rating',
    subtitle: 'NFO-Bewertungen und Plots aktualisieren',
    icon: 'mdi-star-plus',
    items: [
      { title: 'New run', to: '/addrating', icon: 'mdi-star-plus' },
      { title: 'Runs', to: '/addrating/runs', icon: 'mdi-format-list-bulleted' },
    ],
  },
  scraper: {
    label: 'Scraper',
    subtitle: 'NFOs für fehlende Metadaten erzeugen',
    icon: 'mdi-file-document-plus',
    items: [
      { title: 'New run', to: '/scraper', icon: 'mdi-file-document-plus' },
      { title: 'Runs', to: '/scraper/runs', icon: 'mdi-format-list-bulleted' },
      { title: 'Results', to: '/scraper/results', icon: 'mdi-format-list-checks' },
      { title: 'Genres', to: '/scraper/genres', icon: 'mdi-tag-multiple' },
      { title: 'Ignored dirs', to: '/scraper/ignored-dirs', icon: 'mdi-folder-remove' },
    ],
  },
  movetranscoded: {
    label: 'Move Transcoded',
    subtitle: 'Transcodes in den TV-Pool verschieben und Serien gruppieren',
    icon: 'mdi-swap-horizontal',
    items: [
      { title: 'New run', to: '/movetranscoded', icon: 'mdi-swap-horizontal' },
      { title: 'Runs', to: '/movetranscoded/runs', icon: 'mdi-format-list-bulleted' },
      { title: 'Plan', to: '/movetranscoded/plan', icon: 'mdi-file-tree' },
      { title: 'Duplicates', to: '/movetranscoded/duplicates', icon: 'mdi-folder-multiple' },
      { title: 'Audit', to: '/movetranscoded/audit', icon: 'mdi-clipboard-check' },
      { title: 'Config', to: '/movetranscoded/config', icon: 'mdi-cog' },
    ],
  },
}
