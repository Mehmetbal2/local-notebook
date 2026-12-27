import { clearTokens, getRefreshToken, getToken, setMediaToken, setTokens } from './auth'

const API_BASE = import.meta.env.VITE_API_BASE || ''
const LOCK_NAME = 'local-notebook-token-refresh'

/** Run `task` in one tab at a time. A refresh token works once, and using it twice ends the sign-in. */
async function exclusively<T>(task: () => Promise<T>): Promise<T> {
  // Not available on plain-http addresses other than localhost.
  if (typeof navigator !== 'undefined' && navigator.locks) {
    return navigator.locks.request(LOCK_NAME, task) as Promise<T>
  }
  return task()
}

let running: Promise<boolean> | null = null

/**
 * Exchange the refresh token for new tokens after the server refused `refusedToken`.
 * Resolves to true when a newer access token is available. False means the sign-in is over;
 * a server that cannot be reached throws instead, so nobody is signed out by a restart.
 */
export function refreshTokens(refusedToken: string | null): Promise<boolean> {
  running ??= exclusively(async () => {
    const current = getToken()
    // Another tab (or an earlier request of this one) has renewed it already.
    if (current && current !== refusedToken) return true
    const refreshToken = getRefreshToken()
    if (!refreshToken) return false

    const response = await fetch(`${API_BASE}/api/auth/refresh`, {
      method: 'POST',
      headers: { Authorization: `Bearer ${refreshToken}` }
    })
    if (response.status === 401) return false
    if (!response.ok) throw new Error(`HTTP ${response.status}`)
    const data = await response.json()
    setTokens(data.access_token, data.refresh_token)
    if (data.media_token) setMediaToken(data.media_token, Number(data.media_token_expires_in) || 0)
    return true
  }).finally(() => {
    running = null
  })
  return running
}

let leaving = false

/** The sign-in is over: forget it and show the sign-in page. */
export function goToLogin() {
  if (leaving) return
  leaving = true
  clearTokens()
  setTimeout(() => { leaving = false }, 3000)
  window.location.href = '/login'
}

/**
 * `fetch` for API paths ("/api/..."): adds the access token, and renews it once when it has
 * expired. Ends on the sign-in page when that is not possible.
 */
export async function authFetch(path: string, init: RequestInit = {}): Promise<Response> {
  const send = (token: string | null) => {
    const headers = new Headers(init.headers)
    if (token) headers.set('Authorization', `Bearer ${token}`)
    return fetch(`${API_BASE}${path}`, { ...init, headers })
  }

  const token = getToken()
  const response = await send(token)
  if (response.status !== 401) return response
  if (await refreshTokens(token)) {
    const retried = await send(getToken())
    if (retried.status !== 401) return retried
  }
  goToLogin()
  return response
}
