import assert from 'node:assert/strict'
import { beforeEach, describe, it } from 'node:test'
import { effectScope, ref } from 'vue'
import { readEvents } from '@/services/chatStream'
import type { Message, Session } from '@/types'
import { summarizeToolActivity, useChatTurns } from '@/views/projectPage/useChatTurns'
import { eventStream, json, mockFetch, until, type FetchCall } from './helpers'

function session(id: string): Session {
  return { id, project_id: 'p', title: `Sohbet ${id}`, created_at: '', updated_at: '' } as Session
}

/** The chat part of a project page, showing chat `s1`. */
function openPage(fileIds: string[] = ['f1']) {
  const messages = ref<Message[]>([])
  const currentSession = ref<Session | null>(session('s1'))
  const elsewhere: [string, boolean][] = []
  const chat = effectScope().run(() => useChatTurns({
    messages,
    currentSession,
    fileIds: () => fileIds,
    webSearch: () => false,
    agentRole: () => 'default',
    onTools: () => {},
    onWorkflowStarted: () => {},
    onFeatureStarted: () => {},
    onFinishedElsewhere: (title, failed) => elsewhere.push([title, failed]),
  }))!
  return { messages, currentSession, elsewhere, chat }
}

const text = (message?: Message) =>
  (message?.content_parts || []).map(part => (part.type === 'text' ? part.content : `<${part.type}>`)).join('')

describe('readEvents', () => {
  it('joins events that arrive in pieces, also inside a letter', async () => {
    const received: any[] = []
    for await (const event of readEvents(eventStream([{ type: 'text', content: 'Mâverdî' }, { type: 'done' }], { pieces: 3 }).body!)) {
      received.push(event)
    }
    assert.deepEqual(received, [{ type: 'text', content: 'Mâverdî' }, { type: 'done' }])
  })

  it('skips comment lines and unreadable events', async () => {
    const received: any[] = []
    for await (const event of readEvents(eventStream([': waiting\n\n', 'data: {broken\n\n', { type: 'done' }]).body!)) received.push(event)
    assert.deepEqual(received, [{ type: 'done' }])
  })

  it('gives up on a server that has gone silent', async () => {
    const silent = new ReadableStream<Uint8Array>({ start() {} })
    await assert.rejects(async () => { for await (const _ of readEvents(silent, 20)) { /* nothing arrives */ } })
  })
})

describe('chat turns', () => {
  beforeEach(() => localStorage.setItem('access_token', 'a'))

  it('shows the answer with the ids the server stored', async () => {
    const calls = mockFetch(() => eventStream([
      { type: 'user_message', user_message_id: 'u1' },
      { type: 'tool_executing', tools: [{ name: 'query', display: 'Aranıyor' }] },
      { type: 'text', content: 'Bir ' },
      { type: 'text', content: 'cevap ' },
      { type: 'citation_ref', display_num: 1, file_name: 'a.pdf', segment_id: 'x', summary: '' },
      { type: 'done' },
      { type: 'message_ids', user_message_id: 'u1', assistant_message_id: 'a1' },
    ]))
    const { messages, chat } = openPage()
    chat.ask('Soru')
    assert.equal(chat.isStreaming.value, true)
    await until(() => messages.value[1]?.id === 'a1')
    assert.deepEqual(messages.value.map(m => m.id), ['u1', 'a1'])
    assert.equal(text(messages.value[1]), '<tool_summary>Bir cevap <citation_ref>')
    assert.equal(chat.isStreaming.value, false)
    assert.deepEqual([calls[0]!.url, calls[0]!.body.message, calls[0]!.body.file_ids], ['/api/chat/stream', 'Soru', ['f1']])
  })

  it('keeps what was written when the answer fails, and repeats the stored question', async () => {
    const calls = mockFetch((_call, index) => index === 0
      ? eventStream([
          { type: 'user_message', user_message_id: 'u1' },
          { type: 'text', content: 'Yarım' },
          { type: 'error', message: 'Model yanıt vermedi', has_partial: true },
        ])
      : eventStream([{ type: 'user_message', user_message_id: 'u2' }, { type: 'text', content: 'Tam' }, { type: 'done' }]))
    const { messages, chat } = openPage()
    chat.ask('Soru')
    await until(() => messages.value.length === 2)
    assert.deepEqual([text(messages.value[1]), messages.value[1]!._error, messages.value[1]!.has_partial], ['Yarım', 'Model yanıt vermedi', true])
    chat.askAgain(messages.value[0]!, 'Soru')
    await until(() => messages.value.length === 2 && !messages.value[1]!._error)
    assert.equal(calls[1]!.url, '/api/chat/s1/messages/u1/edit')
    assert.deepEqual([messages.value[0]!.id, text(messages.value[1])], ['u2', 'Tam'])
  })

  it('reports a connection that ends without a result', async () => {
    mockFetch(() => eventStream([{ type: 'user_message', user_message_id: 'u1' }, { type: 'text', content: 'Yarım' }]))
    const { messages, chat } = openPage()
    chat.ask('Soru')
    await until(() => messages.value.length === 2)
    assert.ok(messages.value[1]!._error)
    assert.equal(chat.isStreaming.value, false)
  })

  it('asks a question the server never received as a new one', async () => {
    const calls = mockFetch((_call, index) => index === 0
      ? json({ detail: 'Sunucu meşgul' }, 503)
      : eventStream([{ type: 'user_message', user_message_id: 'u1' }, { type: 'done' }]))
    const { messages, chat } = openPage()
    chat.ask('Soru')
    await until(() => messages.value.length === 2)
    assert.equal(messages.value[1]!._error, 'Sunucu meşgul')
    chat.askAgain(messages.value[0]!, 'Soru')
    await until(() => calls.length === 2)
    assert.equal(calls[1]!.url, '/api/chat/stream')
    await until(() => !chat.isStreaming.value)
  })

  it('keeps answers apart when another chat is opened meanwhile', async () => {
    let finish!: () => void
    mockFetch(() => new Response(new ReadableStream({
      start(controller) {
        const send = (event: object) => controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`))
        send({ type: 'user_message', user_message_id: 'u1' })
        send({ type: 'text', content: 'İlk sohbetin cevabı' })
        finish = () => { send({ type: 'done' }); controller.close() }
      },
    })))
    const { messages, currentSession, elsewhere, chat } = openPage()
    chat.ask('Soru')
    await until(() => chat.streamingParts.value.length > 0)
    currentSession.value = session('s2')
    messages.value = []
    assert.equal(chat.isStreaming.value, false)
    assert.deepEqual(chat.streamingParts.value, [])
    currentSession.value = session('s1')
    assert.equal(chat.isStreaming.value, true, 'the answer is shown again on return')
    currentSession.value = session('s2')
    finish()
    await until(() => elsewhere.length === 1)
    assert.deepEqual([messages.value, elsewhere], [[], [['Sohbet s1', false]]])
  })

  it('keeps a stopped answer and finds its stored id', async () => {
    mockFetch((call) => call.url.startsWith('/api/sessions/s1') ? json({ messages: [
      { id: 'u0', role: 'user' }, { id: 'a0', role: 'assistant' }, { id: 'u1', role: 'user' }, { id: 'a1', role: 'assistant' },
    ] }) : new Response(new ReadableStream({
      start(controller) {
        for (const event of [{ type: 'user_message', user_message_id: 'u1' }, { type: 'text', content: 'Yarım' }]) {
          controller.enqueue(new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`))
        }
      },
    })))
    const { messages, chat } = openPage()
    chat.ask('Soru')
    await until(() => chat.streamingParts.value.length > 0)
    chat.stop()
    assert.equal(chat.isStreaming.value, false)
    assert.match(text(messages.value[1]), /^Yarım\n\n_.+_$/)
    assert.equal(messages.value[1]!._error, undefined)
    await until(() => messages.value[1]!.id === 'a1')
  })

  it('answers without sources are asked for and marked as such', async () => {
    const calls: FetchCall[] = mockFetch(() => eventStream([{ type: 'text', content: 'Genel' }, { type: 'done' }]))
    const { messages, chat } = openPage([])
    chat.ask('Soru')
    await until(() => messages.value.length === 2)
    assert.deepEqual([calls[0]!.body.general_chat, messages.value[1]!.agent_role], [true, 'general'])
  })
})

describe('summarizeToolActivity', () => {
  it('folds tool lines and reasoning into one line and leaves plain answers alone', () => {
    const plain = [{ type: 'text' as const, content: 'x' }]
    assert.deepEqual(summarizeToolActivity(plain, 10), plain)
    const parts = summarizeToolActivity([
      { type: 'reasoning', content: 'r' }, { type: 'text', content: 'x' }, { type: 'tool_status', display: 't' },
    ], 1500)
    assert.deepEqual(parts.map(part => part.type), ['tool_summary', 'text'])
    assert.equal((parts[0] as any).activities.length, 2)
  })
})
