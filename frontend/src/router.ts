import { createRouter, createWebHistory } from 'vue-router'
import JobView from './views/JobView.vue'
import ConfigView from './views/ConfigView.vue'
import SearchMoveView from './views/SearchMoveView.vue'
import SearchMoveConfigView from './views/SearchMoveConfigView.vue'
import HistoryView from './views/HistoryView.vue'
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

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'job', component: JobView },
    { path: '/config', name: 'config', component: ConfigView },
    { path: '/history', name: 'history', component: HistoryView, props: { module: 'dedup' } },
    { path: '/searchmove', name: 'searchmove', component: SearchMoveView },
    { path: '/searchmove/config', name: 'searchmove-config', component: SearchMoveConfigView },
    { path: '/searchmove/history', name: 'searchmove-history', component: HistoryView, props: { module: 'searchmove' } },
    { path: '/addrating', name: 'addrating', component: AddRatingView },
    { path: '/addrating/runs', name: 'addrating-runs', component: AddRatingRunsView },
    { path: '/addrating/runs/:id', name: 'addrating-run', component: AddRatingRunDetailView },
    { path: '/scraper', name: 'scraper', component: ScraperView },
    { path: '/scraper/runs', name: 'scraper-runs', component: ScraperRunsView },
    { path: '/scraper/runs/:id', name: 'scraper-run', component: ScraperRunDetailView },
    { path: '/scraper/results', name: 'scraper-results', component: ScraperResultsView },
    { path: '/scraper/genres', name: 'scraper-genres', component: ScraperGenresView },
    { path: '/scraper/ignored-dirs', name: 'scraper-ignored-dirs', component: ScraperIgnoredDirsView },
    { path: '/movetranscoded', name: 'movetranscoded', component: MoveTranscodedView },
    { path: '/movetranscoded/runs', name: 'movetranscoded-runs', component: MoveTranscodedRunsView },
    { path: '/movetranscoded/runs/:id', name: 'movetranscoded-run', component: MoveTranscodedRunDetailView },
    { path: '/movetranscoded/plan', name: 'movetranscoded-plan', component: MoveTranscodedPlanView },
    { path: '/movetranscoded/duplicates', name: 'movetranscoded-duplicates', component: MoveTranscodedDuplicatesView },
    { path: '/movetranscoded/config', name: 'movetranscoded-config', component: MoveTranscodedConfigView },
  ],
})

export default router
