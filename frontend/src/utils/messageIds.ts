const PREFIX = 'local-'
let counter = 0

/** Id of a message that the server has not stored (yet). */
export function newLocalMessageId(): string {
  counter += 1
  return `${PREFIX}${Date.now()}-${counter}`
}

export function isLocalMessageId(id?: string | null): boolean {
  return !!id && id.startsWith(PREFIX)
}
