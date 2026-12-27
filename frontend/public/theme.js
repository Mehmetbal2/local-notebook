// Runs before the page is drawn, so the dark theme does not start with a white flash.
// The rest is in src/services/theme.ts.
try {
  document.documentElement.dataset.theme = localStorage.getItem('ln.theme') || 'light'
} catch (error) {
  document.documentElement.dataset.theme = 'light'
}
