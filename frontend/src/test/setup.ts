// happy-dom has no visualViewport, which Vuetify overlays read when they open
if (!('visualViewport' in window) || !window.visualViewport) {
  Object.assign(globalThis, {
    visualViewport: Object.assign(new EventTarget(), {
      width: 1280, height: 800, offsetLeft: 0, offsetTop: 0, pageLeft: 0, pageTop: 0, scale: 1,
    }),
  })
}
