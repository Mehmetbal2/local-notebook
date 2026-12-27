import { t } from '../i18n'

/** What to tell the user about a failed request: the server's reason, that it is unreachable, or `fallback`. */
export function requestErrorMessage(error: unknown, fallback: string): string {
  const err = error as { response?: { data?: { detail?: unknown } }; code?: string; isAxiosError?: boolean } | null
  const detail = err?.response?.data?.detail
  if (typeof detail === 'string' && detail.trim()) return detail
  if (err?.isAxiosError && !err.response && err.code !== 'ERR_CANCELED') return t('ui.serverUnreachable')
  return fallback
}
