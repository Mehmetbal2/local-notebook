import assert from 'node:assert/strict'
import { beforeEach, describe, it } from 'node:test'
import { getToken, setTokens } from '@/services/auth'
import { getProjects } from '@/services/api'
import { authFetch, refreshTokens } from '@/services/tokenRefresh'
import { requestErrorMessage } from '@/utils/requestError'
import { json, mockFetch } from './helpers'

describe('expired sign-in', () => {
  beforeEach(() => {
    localStorage.clear()
    window.location.href = 'http://localhost/project/1'
    setTokens('old', 'refresh-1')
  })

  it('renews the tokens once and repeats the request', async () => {
    const calls = mockFetch((call) => {
      if (call.url === '/api/auth/refresh') return json({ access_token: 'new', refresh_token: 'refresh-2' })
      return call.headers.get('Authorization') === 'Bearer new' ? json({ ok: true }) : json({}, 401)
    })
    const responses = await Promise.all([authFetch('/api/a'), authFetch('/api/b')])
    assert.deepEqual(responses.map(response => response.status), [200, 200])
    assert.equal(calls.filter(call => call.url === '/api/auth/refresh').length, 1, 'a refresh token works only once')
    assert.deepEqual([getToken(), localStorage.getItem('refresh_token')], ['new', 'refresh-2'])
  })

  it('renews the tokens for requests of the API client too', async () => {
    mockFetch((call) => {
      if (call.url === '/api/auth/refresh') return json({ access_token: 'new', refresh_token: 'refresh-2' })
      return call.headers.get('Authorization') === 'Bearer new' ? json([{ id: 'p1' }] as object) : json({}, 401)
    })
    assert.deepEqual(await getProjects(), [{ id: 'p1' }])
  })

  it('uses tokens another tab has renewed already', async () => {
    const calls = mockFetch(() => json({}, 500))
    setTokens('from-other-tab', 'refresh-2')
    assert.equal(await refreshTokens('old'), true)
    assert.equal(calls.length, 0)
  })

  it('goes to the sign-in page only when the server refuses the renewal', async () => {
    mockFetch(() => json({}, 401))
    await authFetch('/api/a')
    assert.equal(window.location.href, '/login')
    assert.equal(getToken(), null)
  })

  it('stays signed in while the server is unreachable', async () => {
    mockFetch((call) => {
      if (call.url === '/api/auth/refresh') throw new TypeError('Failed to fetch')
      return json({}, 401)
    })
    await assert.rejects(authFetch('/api/a'))
    assert.equal(getToken(), 'old')
  })
})

describe('requestErrorMessage', () => {
  it('prefers the reason given by the server', () => {
    assert.equal(requestErrorMessage({ response: { data: { detail: 'Dosya boş' } } }, 'yedek'), 'Dosya boş')
    assert.equal(requestErrorMessage({ response: { data: { detail: [{ msg: 'x' }] } } }, 'yedek'), 'yedek')
    assert.equal(requestErrorMessage(new Error('Request failed with status code 500'), 'yedek'), 'yedek')
    assert.notEqual(requestErrorMessage({ isAxiosError: true }, 'yedek'), 'yedek')
  })
})
