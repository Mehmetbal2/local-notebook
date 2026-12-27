// Runs tests/*.test.ts with Node's own test runner. The files are loaded through Vite, so
// they resolve "@/..." imports and TypeScript exactly like the app; no extra packages needed.
import { readdirSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { after } from 'node:test'
import axios from 'axios'
import { createServer } from 'vite'

const folder = dirname(fileURLToPath(import.meta.url))

const server = await createServer({
  root: join(folder, '..'),
  configFile: join(folder, '..', 'vite.config.ts'),
  logLevel: 'warn',
  appType: 'custom',
  server: { middlewareMode: true, hmr: false, ws: false, watch: null },
  optimizeDeps: { noDiscovery: true, include: [] },
})
// The few browser objects the tested modules touch. Set after Vite and Vue were loaded, which
// would otherwise take this for a real browser.
class MemoryStorage {
  #items = new Map()
  getItem(key) { return this.#items.has(key) ? this.#items.get(key) : null }
  setItem(key, value) { this.#items.set(key, String(value)) }
  removeItem(key) { this.#items.delete(key) }
  clear() { this.#items.clear() }
}
globalThis.localStorage = new MemoryStorage()
globalThis.sessionStorage = new MemoryStorage()
globalThis.window = Object.assign(new EventTarget(), {
  location: { href: 'http://localhost/', origin: 'http://localhost' },
  localStorage: globalThis.localStorage,
  navigator: { language: 'tr-TR' },
})
globalThis.document = Object.assign(new EventTarget(), { documentElement: { lang: 'tr' }, title: '' })

after(() => server.close())

// Requests of the API client go through the (mocked) fetch as well.
axios.defaults.adapter = async (config) => {
  const answer = await fetch(axios.getUri(config), {
    method: config.method.toUpperCase(),
    headers: { ...config.headers },
    body: config.data,
  })
  const response = { data: await answer.text(), status: answer.status, statusText: '', headers: {}, config }
  if (config.validateStatus(answer.status)) return response
  throw new axios.AxiosError(`HTTP ${answer.status}`, 'ERR_BAD_RESPONSE', config, null, response)
}

for (const file of readdirSync(folder).filter(name => name.endsWith('.test.ts')).sort()) {
  await server.ssrLoadModule(`/tests/${file}`)
}
