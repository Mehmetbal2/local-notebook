import { computed, onUnmounted, reactive, ref, type Ref } from 'vue'
import { t } from '@/i18n'
import { getSession, type AgentRole, type CitationRef, type FeatureStartedData, type WorkflowStartedData } from '@/services/api'
import { streamChatTurn } from '@/services/chatStream'
import type { ContentPart, Message, Session, ToolExecuting, ToolSummaryActivityPart, ToolSummaryPart } from '@/types'
import { isLocalMessageId, newLocalMessageId } from '@/utils/messageIds'

const COMPACTING_KEY = 'ui.compactingChatHistory'
/** Text arrives in many small pieces; the page is redrawn at most this often. */
const REDRAW_MS = 50
const THINKING_AFTER_MS = 2000

/** A question whose answer is still being written. */
interface ChatTurn {
  sessionId: string
  sessionTitle: string
  parts: ContentPart[]
  startedAt: number
  lastEventAt: number
  general: boolean
  question: Message
}

/** What the open project page shows; answers can go on without it. */
interface ChatView {
  messages: Ref<Message[]>
  currentSession: Ref<Session | null>
  onTools: (tools: ToolExecuting[]) => void
  onWorkflowStarted: (data: WorkflowStartedData) => void
  onFeatureStarted: (data: FeatureStartedData) => void
  onFinishedElsewhere: (sessionTitle: string, failed: boolean) => void
}

interface UseChatTurnsOptions extends ChatView {
  fileIds: () => string[]
  webSearch: () => boolean
  agentRole: () => AgentRole
}

// Kept outside the page component: an answer goes on while another chat or page is open, and
// is shown again on return.
const turns = reactive(new Map<string, ChatTurn>())
const stops = new Map<string, (keepAnswer: boolean) => void>()
/** How many answers have finished per chat; tells a page that was loading to load again. */
const finishedCounts = new Map<string, number>()
const now = ref(Date.now())
let clock: ReturnType<typeof setInterval> | null = null
let view: ChatView | null = null

function updateClock() {
  if (turns.size > 0 && !clock) {
    clock = setInterval(() => { now.value = Date.now() }, 1000)
  } else if (turns.size === 0 && clock) {
    clearInterval(clock)
    clock = null
  }
}

/** Reasoning and tool lines of a finished answer are folded into one "worked for N seconds" line. */
export function summarizeToolActivity(parts: ContentPart[], elapsedMs: number): ContentPart[] {
  const activities: ToolSummaryActivityPart[] = []
  const summarized: ContentPart[] = []
  for (const part of parts) {
    if (part.type !== 'tool_status' && part.type !== 'reasoning') {
      summarized.push(part)
      continue
    }
    if (activities.length === 0) {
      summarized.push({ type: 'tool_summary', elapsed_ms: elapsedMs, activities } satisfies ToolSummaryPart)
    }
    activities.push(part)
  }
  return summarized
}

function citationPart(citation: CitationRef): ContentPart {
  const { type, ...fields } = citation
  if (type === 'segment') return { type: 'citation_ref', ...fields } as ContentPart
  return { type: 'citation_ref', citation_type: type, ...fields } as ContentPart
}

function appendTo(parts: ContentPart[], type: 'text' | 'reasoning', content: string) {
  const last = parts[parts.length - 1]
  if (last && last.type === type) last.content += content
  else parts.push({ type, content })
}

function isShown(sessionId: string): boolean {
  return view?.currentSession.value?.id === sessionId
}

function startTurn(session: Session, question: Message, options: {
  replaceMessageId?: string
  fileIds: string[]
  webSearch: boolean
  agentRole: AgentRole
}) {
  const startedAt = Date.now()
  const sessionId = session.id
  turns.set(sessionId, {
    sessionId,
    sessionTitle: session.title || '',
    parts: [],
    startedAt,
    lastEventAt: startedAt,
    general: options.fileIds.length === 0,
    question,
  })
  const turn = turns.get(sessionId)!
  now.value = startedAt
  updateClock()

  let queue: ((parts: ContentPart[]) => void)[] = []
  let redraw: ReturnType<typeof setTimeout> | null = null
  const flush = () => {
    if (redraw) clearTimeout(redraw)
    redraw = null
    for (const change of queue) change(turn.parts)
    queue = []
    turn.lastEventAt = Date.now()
  }
  const change = (apply: (parts: ContentPart[]) => void) => {
    queue.push(apply)
    redraw ??= setTimeout(flush, REDRAW_MS)
  }

  let answer: Message | null = null
  const close = () => {
    flush()
    turns.delete(sessionId)
    stops.delete(sessionId)
    finishedCounts.set(sessionId, (finishedCounts.get(sessionId) ?? 0) + 1)
    updateClock()
  }
  const finish = (extra: Partial<Message> = {}) => {
    close()
    if (!view) return
    if (!isShown(sessionId)) {
      view.onFinishedElsewhere(turn.sessionTitle, Boolean(extra._error))
      return
    }
    view.messages.value.push({
      id: newLocalMessageId(),
      session_id: sessionId,
      role: 'assistant',
      content_parts: summarizeToolActivity(turn.parts, Date.now() - startedAt),
      created_at: new Date().toISOString(),
      agent_role: turn.general ? 'general' : options.agentRole,
      ...extra,
    })
    answer = view.messages.value[view.messages.value.length - 1]!
  }

  const abort = streamChatTurn(
    {
      sessionId,
      message: question.content || '',
      replaceMessageId: options.replaceMessageId,
      fileIds: options.fileIds.length > 0 ? options.fileIds : undefined,
      enableWebSearch: options.webSearch,
      agentRole: options.agentRole,
      generalChat: turn.general,
    },
    {
      onQuestionSaved: (id) => { question.id = id },
      onText: (content) => change(parts => appendTo(parts, 'text', content)),
      onReasoning: (content) => change(parts => appendTo(parts, 'reasoning', content)),
      onCitation: (citation) => change(parts => parts.push(citationPart(citation))),
      onReasoningCitation: (citation) =>
        change(parts => appendTo(parts, 'reasoning', `{{CITE:${citation.display_num}}}`)),
      onTools: (tools) => {
        change(parts => {
          for (const tool of tools) {
            parts.push({
              type: 'tool_status',
              display: tool.display,
              display_key: tool.display_key || tool.displayKey,
              display_params: tool.display_params || tool.displayParams,
            })
          }
        })
        view?.onTools(tools)
      },
      onWorkflowStarted: (data) => view?.onWorkflowStarted(data),
      onFeatureStarted: (data) => view?.onFeatureStarted(data),
      onCompacting: () =>
        change(parts => parts.push({ type: 'tool_status', display: t(COMPACTING_KEY), display_key: COMPACTING_KEY })),
      onCompacted: (ok) => {
        change(parts => {
          const index = parts.findIndex(part => part.type === 'tool_status' && part.display_key === COMPACTING_KEY)
          if (index !== -1) parts.splice(index, 1)
        })
        if (ok && view && isShown(sessionId)) showCompactDivider(view.messages, question)
      },
      onDone: () => finish(),
      onError: (message, hasPartial) => {
        flush()
        // Tool lines alone are not an answer worth keeping next to the error.
        finish({ _error: message, has_partial: hasPartial && turn.parts.some(part => part.type === 'text') })
      },
      onAnswerSaved: (_questionId, answerId) => {
        if (answer) answer.id = answerId
      },
    },
  )

  stops.set(sessionId, (keepAnswer) => {
    abort()
    if (!keepAnswer) {
      close()
      return
    }
    change(parts => {
      const written = parts.some(part => part.type === 'text')
      parts.push({ type: 'text', content: `${written ? '\n\n' : ''}_${t('ui.generationStopped')}_` })
    })
    finish()
    if (answer) void findStoppedAnswerId(sessionId, question, answer)
  })
}

/** The messages above the line were replaced by a summary for the model (they stay readable). */
function showCompactDivider(messages: Ref<Message[]>, question: Message) {
  const list = messages.value.filter(message => message.role !== 'compact_divider')
  const index = list.findIndex(message => message.id === question.id)
  if (index === -1) return
  list.splice(index, 0, {
    id: 'compact_divider',
    session_id: question.session_id,
    role: 'compact_divider',
    created_at: question.created_at,
  })
  messages.value = list
}

/** A stopped answer is stored after the connection has closed, so its id is asked for afterwards. */
async function findStoppedAnswerId(sessionId: string, question: Message, answer: Message) {
  for (const delay of [600, 1500, 4000]) {
    await new Promise(resolve => setTimeout(resolve, delay))
    try {
      const { messages = [] } = await getSession(sessionId, 30, 0, true)
      const index = isLocalMessageId(question.id)
        ? messages.map(message => message.role).lastIndexOf('user')
        : messages.findIndex(message => message.id === question.id)
      if (index === -1) continue
      if (isLocalMessageId(question.id)) question.id = messages[index]!.id
      const stored = messages.slice(index + 1).find(message => message.role === 'assistant')
      if (stored) {
        answer.id = stored.id
        return
      }
    } catch (error) {
      console.warn('Could not look up the stopped answer:', error)
    }
  }
}

export function useChatTurns(options: UseChatTurnsOptions) {
  const { messages, currentSession } = options
  const ownView: ChatView = options
  view = ownView
  onUnmounted(() => {
    if (view === ownView) view = null
  })

  const activeTurn = computed(() => (currentSession.value ? turns.get(currentSession.value.id) : undefined))
  const isStreaming = computed(() => activeTurn.value !== undefined)
  const streamingParts = computed<ContentPart[]>(() => activeTurn.value?.parts ?? [])
  const streamingElapsedMs = computed(() => (activeTurn.value ? Math.max(1, now.value - activeTurn.value.startedAt) : 0))
  const isThinking = computed(() =>
    activeTurn.value !== undefined && now.value - activeTurn.value.lastEventAt >= THINKING_AFTER_MS
  )

  function begin(session: Session, question: Message, replaceMessageId?: string) {
    startTurn(session, question, {
      replaceMessageId,
      fileIds: options.fileIds(),
      webSearch: options.webSearch(),
      agentRole: options.agentRole(),
    })
  }

  function ask(text: string) {
    const session = currentSession.value
    if (!session || isStreaming.value) return
    messages.value.push({
      id: newLocalMessageId(),
      session_id: session.id,
      role: 'user',
      content: text,
      created_at: new Date().toISOString(),
    })
    begin(session, messages.value[messages.value.length - 1]!)
  }

  /** Ask a question of this chat again, changed or not; the messages after it are replaced. */
  function askAgain(question: Message, text: string) {
    const session = currentSession.value
    const index = messages.value.findIndex(message => message.id === question.id)
    if (!session || isStreaming.value || index === -1) return
    const target = messages.value[index]!
    target.content = text
    target.content_parts = undefined
    messages.value = messages.value.slice(0, index + 1)
    // A question the server never received is simply asked.
    begin(session, target, isLocalMessageId(target.id) ? undefined : target.id)
  }

  function stop() {
    if (currentSession.value) stops.get(currentSession.value.id)?.(true)
  }

  /** The chat is being deleted: end its answer without keeping it. */
  function discard(sessionId: string) {
    stops.get(sessionId)?.(false)
  }

  /** Load a chat; when its answer finished while it was loading, load it once more. */
  async function loadSession(sessionId: string, limit: number): Promise<Session> {
    const finishedBefore = finishedCounts.get(sessionId)
    const session = await getSession(sessionId, limit, 0)
    if (finishedCounts.get(sessionId) === finishedBefore) return session
    return getSession(sessionId, limit, 0)
  }

  return {
    isStreaming,
    isThinking,
    streamingParts,
    streamingElapsedMs,
    ask,
    askAgain,
    stop,
    discard,
    loadSession,
    isAnswering: (sessionId: string) => turns.has(sessionId),
  }
}
