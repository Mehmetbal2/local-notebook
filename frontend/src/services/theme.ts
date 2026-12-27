import { computed, ref } from 'vue'

export type Theme = 'light' | 'dark' | 'system'

const STORAGE_KEY = 'ln.theme'
export const THEMES: readonly Theme[] = ['light', 'dark', 'system']

function readTheme(): Theme {
  try {
    const stored = localStorage.getItem(STORAGE_KEY)
    return THEMES.includes(stored as Theme) ? (stored as Theme) : 'light'
  } catch {
    return 'light'
  }
}

export const theme = ref<Theme>(readTheme())

const systemDark = window.matchMedia('(prefers-color-scheme: dark)')
const systemIsDark = ref(systemDark.matches)

export const isDark = computed(() => theme.value === 'dark' || (theme.value === 'system' && systemIsDark.value))

function apply() {
  document.documentElement.dataset.theme = theme.value
  // The browser's own bars take the colour of the page.
  document.querySelector('meta[name="theme-color"]')?.setAttribute('content', isDark.value ? '#131417' : '#edf1f9')
}

export function setTheme(value: Theme) {
  theme.value = value
  try {
    localStorage.setItem(STORAGE_KEY, value)
  } catch {
    // Storage unavailable: the choice lasts until the page is closed.
  }
  apply()
}

export function installTheme() {
  systemDark.addEventListener('change', (event) => {
    systemIsDark.value = event.matches
    apply()
  })
  // A choice made in another tab applies here too.
  window.addEventListener('storage', (event) => {
    if (event.key !== STORAGE_KEY) return
    theme.value = readTheme()
    apply()
  })
  apply()
}
