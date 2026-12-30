import type { Message } from '../types'

export const TERMINAL_TASK_STATUSES = new Set([
  'completed', 'failed', 'cancelled', 'canceled', 'error', 'timeout',
])

export interface TaskSnapshot {
  id?: string
  conversation_id?: string
  status?: string
  error?: string
  result?: string
  [key: string]: any
}

export const errorText = (error: unknown) => error instanceof Error ? error.message : String(error || 'Unknown error')

export function isTerminalTaskStatus(status: unknown): boolean {
  return TERMINAL_TASK_STATUSES.has(String(status || '').toLowerCase())
}

export function fallbackTaskMessage(task: TaskSnapshot, runId: string, reloadError?: unknown): Message {
  const status = String(task.status || 'unknown')
  const taskError = String(task.error || '').trim()
  const result = String(task.result || '').trim()
  let content = taskError
    ? `Task ${status}: ${taskError}`
    : result || `Task ${status}; no response was recorded. Open Operations for details.`
  if (reloadError) content += `\n\nThe saved response could not be reloaded: ${errorText(reloadError)}`
  return {
    id: `task-${runId}-fallback`, role: 'assistant', content, run_id: runId,
    created_at: new Date().toISOString(), metadata: { fallback: true },
  }
}

/** Keep a real persisted answer, or make a missing/failed answer visible. */
export function withFallbackMessage(messages: Message[], task: TaskSnapshot, runId: string, reloadError?: unknown): Message[] {
  const runMessages = messages.filter(message => message.run_id === runId && message.role === 'assistant')
  const status = String(task.status || '').toLowerCase()
  const failed = ['failed', 'cancelled', 'canceled', 'error', 'timeout'].includes(status)
  const taskError = String(task.error || '').trim()
  const hasError = !taskError || runMessages.some(message =>
    message.content?.includes(taskError) || /^task (failed|cancelled|canceled|error|timeout)/i.test(message.content || ''))
  const hasContent = runMessages.some(message => message.content?.trim())
  // A persisted partial (stop mid-stream) is authoritative: the backend saved exactly
  // what the user saw, so never bury it under a synthetic "Task cancelled" row.
  const hasKeptPartial = runMessages.some(message =>
    (message.metadata as { partial?: boolean } | undefined)?.partial === true)
  if (hasContent && (hasKeptPartial || !failed || hasError)) return messages
  const fallback = fallbackTaskMessage(task, runId, reloadError)
  const emptyIndex = messages.findIndex(message => message.run_id === runId && message.role === 'assistant' && !message.content?.trim())
  if (emptyIndex >= 0) {
    return messages.map((message, index) => index === emptyIndex ? { ...message, ...fallback, id: message.id } : message)
  }
  return [...messages, fallback]
}

export interface WatchTaskOptions {
  runId: string
  getTask: (runId: string) => Promise<TaskSnapshot>
  sleep?: (milliseconds: number) => Promise<void>
  pollMs?: number
  onRunning?: (task: TaskSnapshot) => void
  onError?: (error: unknown, consecutiveFailures: number) => void
}

/**
 * Follow a task until the backend reaches a terminal state.
 *
 * There is intentionally no iteration or wall-clock deadline: autonomous tasks
 * can legitimately run for much longer than a chat request.  A failed status
 * request is reported to the caller but does not end the watch, because the
 * backend task may still be running while the API connection recovers.
 */
export async function watchTaskUntilDone({
  runId,
  getTask,
  sleep = milliseconds => new Promise(resolve => setTimeout(resolve, milliseconds)),
  pollMs = 1500,
  onRunning,
  onError,
}: WatchTaskOptions): Promise<TaskSnapshot> {
  let consecutiveFailures = 0
  while (true) {
    try {
      const task = await getTask(runId)
      if (!task) throw new Error('Task status returned no data')
      consecutiveFailures = 0
      if (isTerminalTaskStatus(task.status)) return task
      onRunning?.(task)
    } catch (error) {
      consecutiveFailures += 1
      onError?.(error, consecutiveFailures)
    }
    await sleep(pollMs)
  }
}
