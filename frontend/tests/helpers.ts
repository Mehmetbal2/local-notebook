/** A server answer that streams the given events, optionally ending without "done". */
export function eventStream(events: (object | string)[], options: { pieces?: number } = {}): Response {
  const text = events
    .map(event => (typeof event === 'string' ? event : `data: ${JSON.stringify(event)}\n\n`))
    .join('')
  const bytes = new TextEncoder().encode(text)
  const size = options.pieces ?? bytes.length
  return new Response(new ReadableStream({
    start(controller) {
      for (let i = 0; i < bytes.length; i += size) controller.enqueue(bytes.slice(i, i + size))
      controller.close()
    },
  }))
}

export function json(body: object, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } })
}

export type FetchCall = { url: string; headers: Headers; body: any }

/** Replace fetch: `answer` gets each request; the calls are recorded. */
export function mockFetch(answer: (call: FetchCall, index: number) => Response | Promise<Response>): FetchCall[] {
  const calls: FetchCall[] = []
  globalThis.fetch = (async (input: any, init: RequestInit = {}) => {
    const call = {
      url: String(input),
      headers: new Headers(init.headers),
      body: typeof init.body === 'string' ? JSON.parse(init.body) : null,
    }
    calls.push(call)
    const response = await answer(call, calls.length - 1)
    if (init.signal?.aborted) throw new DOMException('aborted', 'AbortError')
    return response
  }) as typeof fetch
  return calls
}

export async function until(condition: () => boolean, timeoutMs = 2000) {
  const end = Date.now() + timeoutMs
  while (!condition()) {
    if (Date.now() > end) throw new Error('condition not met in time')
    await new Promise(resolve => setTimeout(resolve, 5))
  }
}
