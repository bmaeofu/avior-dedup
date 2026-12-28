import { createRouter, createWebHistory } from 'vue-router'
import type { RouteRecordRaw } from 'vue-router'
import ModuleLayout from './layouts/ModuleLayout.vue'
import JobView from './views/JobView.vue'
import ConfigView from './views/ConfigView.vue'
import DedupRunsView from './views/DedupRunsView.vue'
import DedupRunDetailView from './views/DedupRunDetailView.vue'
import SearchMoveView from './views/SearchMoveView.vue'
import SearchMoveConfigView from './views/SearchMoveConfigView.vue'
import SearchMoveRunsView from './views/SearchMoveRunsView.vue'
import SearchMoveRunDetailView from './views/SearchMoveRunDetailView.vue'
import AddRatingView from './views/AddRatingView.vue'
import AddRatingRunsView from './views/AddRatingRunsView.vue'
import AddRatingRunDetailView from './views/AddRatingRunDetailView.vue'
import ScraperView from './views/ScraperView.vue'
import ScraperRunsView from './views/ScraperRunsView.vue'
import ScraperRunDetailView from './views/ScraperRunDetailView.vue'
import ScraperResultsView from './views/ScraperResultsView.vue'
import ScraperGenresView from './views/ScraperGenresView.vue'
import ScraperIgnoredDirsView from './views/ScraperIgnoredDirsView.vue'
import MoveTranscodedView from './views/MoveTranscodedView.vue'
import MoveTranscodedRunsView from './views/MoveTranscodedRunsView.vue'
import MoveTranscodedRunDetailView from './views/MoveTranscodedRunDetailView.vue'
import MoveTranscodedPlanView from './views/MoveTranscodedPlanView.vue'
import MoveTranscodedDuplicatesView from './views/MoveTranscodedDuplicatesView.vue'
import MoveTranscodedConfigView from './views/MoveTranscodedConfigView.vue'
import MoveTranscodedAuditView from './views/MoveTranscodedAuditView.vue'
import NotFoundView from './views/NotFoundView.vue'

declare module 'vue-router' {
  interface RouteMeta {
    /** Module key from moduleNav.ts; set on every module layout route. */
    module?: string
    /** Locale key of the breadcrumb label; set on every leaf route. */
    pageKey?: string
  }
}

// One layout route per module: the layout renders the module header and its
// tabs, the children keep their URLs exactly as before.
const routes: RouteRecordRaw[] = [
  {
    path: '/',
    component: ModuleLayout,
    meta: { module: 'dedup' },
    children: [
      { path: '', name: 'job', component: JobView, meta: { pageKey: 'nav.newRun' } },
      { path: 'config', name: 'config', component: ConfigView, meta: { pageKey: 'nav.settings' } },
      { path: 'runs', name: 'dedup-runs', component: DedupRunsView, meta: { pageKey: 'nav.runs' } },
      { path: 'runs/:id', name: 'dedup-run', component: DedupRunDetailView, meta: { pageKey: 'nav.runDetail' } },
      // old address, kept for bookmarks
      { path: 'history', redirect: '/runs' },
    ],
  },
  {
    path: '/searchmove',
    component: ModuleLayout,
    meta: { module: 'searchmove' },
    children: [
      { path: '', name: 'searchmove', component: SearchMoveView, meta: { pageKey: 'nav.newRun' } },
      { path: 'config', name: 'searchmove-config', component: SearchMoveConfigView, meta: { pageKey: 'nav.settings' } },
      { path: 'runs', name: 'searchmove-runs', component: SearchMoveRunsView, meta: { pageKey: 'nav.runs' } },
      { path: 'runs/:id', name: 'searchmove-run', component: SearchMoveRunDetailView, meta: { pageKey: 'nav.runDetail' } },
      { path: 'history', redirect: '/searchmove/runs' },
    ],
  },
  {
    path: '/addrating',
    component: ModuleLayout,
    meta: { module: 'addrating' },
    children: [
      { path: '', name: 'addrating', component: AddRatingView, meta: { pageKey: 'nav.newRun' } },
      { path: 'runs', name: 'addrating-runs', component: AddRatingRunsView, meta: { pageKey: 'nav.runs' } },
      { path: 'runs/:id', name: 'addrating-run', component: AddRatingRunDetailView, meta: { pageKey: 'nav.runDetail' } },
    ],
  },
  {
    path: '/scraper',
    component: ModuleLayout,
    meta: { module: 'scraper' },
    children: [
      { path: '', name: 'scraper', component: ScraperView, meta: { pageKey: 'nav.newRun' } },
      { path: 'runs', name: 'scraper-runs', component: ScraperRunsView, meta: { pageKey: 'nav.runs' } },
      { path: 'runs/:id', name: 'scraper-run', component: ScraperRunDetailView, meta: { pageKey: 'nav.runDetail' } },
      { path: 'results', name: 'scraper-results', component: ScraperResultsView, meta: { pageKey: 'nav.results' } },
      { path: 'genres', name: 'scraper-genres', component: ScraperGenresView, meta: { pageKey: 'nav.genres' } },
      { path: 'ignored-dirs', name: 'scraper-ignored-dirs', component: ScraperIgnoredDirsView, meta: { pageKey: 'nav.ignoredDirs' } },
    ],
  },
  {
    path: '/movetranscoded',
    component: ModuleLayout,
    meta: { module: 'movetranscoded' },
    children: [
      { path: '', name: 'movetranscoded', component: MoveTranscodedView, meta: { pageKey: 'nav.newRun' } },
      { path: 'runs', name: 'movetranscoded-runs', component: MoveTranscodedRunsView, meta: { pageKey: 'nav.runs' } },
      { path: 'runs/:id', name: 'movetranscoded-run', component: MoveTranscodedRunDetailView, meta: { pageKey: 'nav.runDetail' } },
      { path: 'plan', name: 'movetranscoded-plan', component: MoveTranscodedPlanView, meta: { pageKey: 'nav.plan' } },
      { path: 'duplicates', name: 'movetranscoded-duplicates', component: MoveTranscodedDuplicatesView, meta: { pageKey: 'nav.duplicates' } },
      { path: 'audit', name: 'movetranscoded-audit', component: MoveTranscodedAuditView, meta: { pageKey: 'nav.audit' } },
      { path: 'config', name: 'movetranscoded-config', component: MoveTranscodedConfigView, meta: { pageKey: 'nav.settings' } },
    ],
  },
  // real 404 for every unmatched path — the SPA fallback must not swallow
  // typos into a blank page
  { path: '/:pathMatch(.*)*', name: 'not-found', component: NotFoundView, meta: { pageKey: 'nav.notFound' } },
]

const router = createRouter({
  history: createWebHistory(),
  routes,
})

export default router
