import { describe, expect, it, vi } from 'vitest'
import { withFallbackMessage, watchTaskUntilDone, type TaskSnapshot } from '../src/services/taskLifecycle'
import type { Message } from '../src/types'

describe('chat task lifecycle', () => {
  it('keeps a long-running chat attached beyond the old 180-poll cutoff', async () => {
    let calls = 0
    const task = await watchTaskUntilDone({
      runId: 'run-long',
      pollMs: 0,
      sleep: async () => {},
      getTask: async () => {
        calls += 1
        return calls <= 181
          ? { status: 'running' }
          : { status: 'failed', error: 'clone failed' }
      },
    })

    // The previous chat implementation gave up after 180 iterations and hid
    // the live card while this task was still running.
    expect(calls).toBe(182)
    expect(task.status).toBe('failed')
    expect(task.error).toBe('clone failed')
  })

  it('reports transient status errors but continues until the real result', async () => {
    const onError = vi.fn()
    let calls = 0
    const task = await watchTaskUntilDone({
      runId: 'run-reconnect',
      pollMs: 0,
      sleep: async () => {},
      onError,
      getTask: async () => {
        calls += 1
        if (calls === 1) throw new Error('socket reconnecting')
        return { status: calls === 2 ? 'running' : 'completed', result: 'done' }
      },
    })

    expect(task.result).toBe('done')
    expect(calls).toBe(3)
    expect(onError).toHaveBeenCalledTimes(1)
  })

  it('keeps a failed task error visible when only a partial answer was persisted', () => {
    const messages: Message[] = [{
      id: 'assistant-1', role: 'assistant', run_id: 'run-failed', content: 'partial answer',
      created_at: new Date().toISOString(),
    }]
    const task: TaskSnapshot = { status: 'failed', error: 'git clone failed' }
    const result = withFallbackMessage(messages, task, 'run-failed')

    expect(result).toHaveLength(2)
    expect(result[0].content).toBe('partial answer')
    expect(result[1].content).toContain('git clone failed')
  })

  it('does not duplicate a completed persisted answer', () => {
    const messages: Message[] = [{
      id: 'assistant-1', role: 'assistant', run_id: 'run-done', content: 'finished answer',
      created_at: new Date().toISOString(),
    }]
    const result = withFallbackMessage(messages, { status: 'completed', result: 'finished answer' }, 'run-done')

    expect(result).toBe(messages)
    expect(result).toHaveLength(1)
  })
})
