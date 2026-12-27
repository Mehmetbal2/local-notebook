import { getModelOutputLanguage, t } from '../i18n'
import type { AgentRole, CitationRef, FeatureStartedData, WorkflowStartedData } from './api'
import type { ToolExecuting } from '../types'
import { authFetch } from './tokenRefresh'

export interface ChatTurnRequest {
  sessionId: string
  message: string
  /** Set to repeat or edit an earlier question: it and everything after it are replaced. */
  replaceMessageId?: string
  fileIds?: string[]
  enableWebSearch?: boolean
  agentRole?: AgentRole
  /** No sources selected: answer from general knowledge, without citations. */
  generalChat?: boolean
}

export interface ChatTurnCallbacks {
  /** The question is stored under this id (sent before the answer starts). */
  onQuestionSaved: (userMessageId: string) => void
  onText: (content: string) => void
  onReasoning: (content: string) => void
  onCitation: (citation: CitationRef) => void
  onReasoningCitation: (citation: CitationRef) => void
  onTools: (tools: ToolExecuting[]) => void
  onWorkflowStarted: (data: WorkflowStartedData) => void
  onFeatureStarted: (data: FeatureStartedData) => void
  onCompacting: () => void
  onCompacted: (ok: boolean) => void
  onDone: () => void
  /** `hasPartial`: part of the answer had already arrived and is kept. */
  onError: (message: string, hasPartial: boolean) => void
  onAnswerSaved: (userMessageId: string, assistantMessageId: string) => void
}

function toCitation(data: any): CitationRef {
  switch (data.citation_type) {
    case 'web':
      return {
        type: 'web',
        display_num: data.display_num,
        title: data.title,
        url: data.url,
        snippet: data.snippet,
        source: data.source || '',
        published_date: data.published_date || '',
        favicon: data.favicon || ''
      }
    case 'image':
      return {
        type: 'image',
        display_num: data.display_num,
        file_id: data.file_id,
        file_name: data.file_name,
        image_name: data.image_name,
        image_index: data.image_index,
        page: data.page
      }
    default:
      // Passages, including passages of audio recordings.
      return {
        type: 'segment',
        display_num: data.display_num,
        file_name: data.file_name,
        segment_id: data.segment_id,
        summary: data.summary
      }
  }
}

/** The server sends at least a comment line every 10 seconds while it works on an answer. */
const SILENCE_LIMIT_MS = 45_000

async function readOrGiveUp(reader: ReadableStreamDefaultReader<Uint8Array>, limitMs: number) {
  let timer: ReturnType<typeof setTimeout> | undefined
  const silence = new Promise<never>((_, reject) => {
    timer = setTimeout(() => reject(new Error('No data from the server')), limitMs)
  })
  try {
    return await Promise.race([reader.read(), silence])
  } finally {
    clearTimeout(timer)
  }
}

/** Yields the events of a server-sent event stream ("data: {json}" lines). */
export async function* readEvents(
  body: ReadableStream<Uint8Array>,
  silenceLimitMs = SILENCE_LIMIT_MS
): AsyncGenerator<any> {
  const reader = body.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  try {
    while (true) {
      const { done, value } = await readOrGiveUp(reader, silenceLimitMs)
      buffer += done ? decoder.decode() : decoder.decode(value, { stream: true })
      const lines = buffer.split('\n')
      buffer = done ? '' : lines.pop() ?? ''
      for (const line of lines) {
        if (!line.startsWith('data: ')) continue
        let event: any
        try {
          event = JSON.parse(line.slice(6))
        } catch {
          console.warn('Unreadable stream event skipped:', line.slice(0, 200))
          continue
        }
        yield event
      }
      if (done) return
    }
  } finally {
    // Also ends the request when reading stopped early.
    void reader.cancel().catch(() => {})
  }
}

async function errorText(response: Response): Promise<string> {
  if (response.status === 429) return t('ui.tooManyRequestsTryAgainLater')
  try {
    const { detail } = await response.json()
    if (typeof detail === 'string' && detail) return detail
  } catch {
    // Not a JSON answer (e.g. from a proxy).
  }
  return t('ui.serverErrorWithStatus', { status: response.status })
}

/** Ask a question and follow its answer. Returns a function that stops the answer. */
export function streamChatTurn(request: ChatTurnRequest, callbacks: ChatTurnCallbacks): () => void {
  const controller = new AbortController()
  const replacing = request.replaceMessageId !== undefined
  const path = replacing
    ? `/api/chat/${request.sessionId}/messages/${request.replaceMessageId}/edit`
    : '/api/chat/stream'
  const body = {
    ...(replacing ? { content: request.message } : { session_id: request.sessionId, message: request.message }),
    file_ids: request.fileIds,
    enable_web_search: request.enableWebSearch ?? false,
    agent_role: request.agentRole ?? 'default',
    output_language: getModelOutputLanguage(),
    general_chat: request.generalChat ?? false
  }

  let received = false
  let finished = false

  const fail = (message: string, hasPartial = received) => {
    if (finished) return
    finished = true
    callbacks.onError(message, hasPartial)
  }

  const handle = (event: any) => {
    switch (event.type) {
      case 'user_message':
        callbacks.onQuestionSaved(event.user_message_id)
        break
      case 'text':
        received = true
        callbacks.onText(event.content)
        break
      case 'reasoning':
        callbacks.onReasoning(event.content)
        break
      case 'citation_ref':
        received = true
        callbacks.onCitation(toCitation(event))
        break
      case 'reasoning_citation_ref':
        callbacks.onReasoningCitation(toCitation(event))
        break
      case 'tool_executing':
        callbacks.onTools(event.tools || [])
        break
      case 'workflow_started':
        callbacks.onWorkflowStarted(event)
        break
      case 'feature_started':
        callbacks.onFeatureStarted(event)
        break
      case 'compacting':
        callbacks.onCompacting()
        break
      case 'compact_done':
      case 'compact_failed':
        callbacks.onCompacted(event.type === 'compact_done')
        break
      case 'done':
        finished = true
        callbacks.onDone()
        break
      case 'error':
        fail(event.message, Boolean(event.has_partial))
        break
      case 'message_ids':
        callbacks.onAnswerSaved(event.user_message_id, event.assistant_message_id)
        break
    }
  }

  void (async () => {
    try {
      const response = await authFetch(path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: controller.signal
      })
      if (!response.ok || !response.body) {
        fail(await errorText(response))
        return
      }
      for await (const event of readEvents(response.body)) handle(event)
      // The server closed the connection without finishing (it was restarted, for example).
      fail(t('ui.answerConnectionLost'))
    } catch (error) {
      if (controller.signal.aborted) return
      console.error('Chat stream failed:', error)
      fail(t('ui.answerConnectionLost'))
    }
  })()

  return () => {
    finished = true
    controller.abort()
  }
}
