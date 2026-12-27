import { createApp } from 'vue'
import App from './App.vue'
import router from './router'
import { i18n } from './i18n'
import { vKeyActivate } from './directives/keyActivate'
import { installTheme } from './services/theme'
import { installUiLanguageFetch } from './services/uiLanguageHeader'
import { installGlobalTooltip } from './utils/globalTooltip'
import { refreshMediaToken, startMediaTokenRefresh } from './services/api'
import './assets/main.css'

// Favicons in web citations come from arbitrary sites; when one fails to load,
// swap in the generic globe icon that is rendered right after it.
document.addEventListener(
  'error',
  (event) => {
    const target = event.target
    if (target instanceof HTMLImageElement && target.classList.contains('web-favicon')) {
      target.style.display = 'none'
      const fallback = target.nextElementSibling
      if (fallback instanceof SVGElement) fallback.style.display = 'inline'
    }
  },
  true,
)

// After an update, a page that is still open asks for files of the old build that are gone.
window.addEventListener('vite:preloadError', (event) => {
  const key = 'ln.reloadedForUpdate'
  const last = Number(sessionStorage.getItem(key) || 0)
  if (Date.now() - last < 30_000) return // Reloading did not help: show the error instead.
  sessionStorage.setItem(key, String(Date.now()))
  event.preventDefault()
  window.location.reload()
})

installTheme()
installUiLanguageFetch()
installGlobalTooltip()

const app = createApp(App)
app.directive('key-activate', vKeyActivate)
app.use(i18n)
app.use(router)

// Preview images and audio need a media token in their URL; get one before the first
// render (at most ~3 s), then keep it fresh in the background.
void Promise.race([refreshMediaToken(), new Promise((resolve) => setTimeout(resolve, 3000))]).finally(() => {
  app.mount('#app')
  startMediaTokenRefresh()
})
