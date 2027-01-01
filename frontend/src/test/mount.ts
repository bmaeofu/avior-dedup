import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { h, type Component } from 'vue'
import { createMemoryHistory, createRouter, RouterView, type Router } from 'vue-router'
import { VApp } from 'vuetify/components'
import ConfirmDialog from '../components/ConfirmDialog.vue'
import HelpDialog from '../components/HelpDialog.vue'
import { i18n } from '../i18n'
import { vuetify } from '../vuetify'

interface MountOptions {
  props?: Record<string, unknown>
  slots?: Record<string, () => unknown>
  /** Address of the component; every other address shows an empty page. */
  path?: string
  /** Address to open when `path` has parameters. */
  at?: string
}

/** Mount a component as a page of a small app, with everything App.vue provides. */
export async function mountApp(
  component: Component,
  { props = {}, slots = {}, path = '/test', at = path }: MountOptions = {},
): Promise<{ wrapper: VueWrapper; router: Router }> {
  const router = createRouter({
    history: createMemoryHistory(),
    routes: [
      { path, component: { render: () => h(component, props, slots) } },
      { path: '/:rest(.*)*', component: { render: () => null } },
    ],
  })
  await router.push(at)
  const wrapper = mount(
    { render: () => h(VApp, null, { default: () => [h(RouterView), h(ConfirmDialog), h(HelpDialog)] }) },
    { attachTo: document.body, global: { plugins: [i18n, vuetify, router] } },
  )
  await flushPromises()
  return { wrapper, router }
}
