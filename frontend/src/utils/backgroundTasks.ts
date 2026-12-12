import { onScopeDispose, ref, shallowRef } from 'vue'
import { safeSessionGet, safeSessionSet, safeSessionRemove } from './storage'
import { ApiError } from '../api/client'
import { getBackgroundTask } from '../api/stage2'
import type { BackgroundTaskOut, BackgroundTasksOut, TaskResults } from '../types/stage2'
import { taskErrorText, userErrorText } from './errorText'

export const queue = shallowRef<BackgroundTasksOut>({ active_count: 0, tasks: [] })
export const queueChange = ref(0)
export const pollingInterval = 1800
export const taskActive = (task: BackgroundTaskOut) => task.status === 'queued' || task.status === 'running'
export const taskStatus = { queued: '排队中', running: '进行中', succeeded: '已完成', failed: '失败' } as const
export const taskProgress = (task: BackgroundTaskOut) =>
  userErrorText(task.progress_text, 0, task.progress_total ? '第 ' + task.progress_current + '/' + task.progress_total + ' 段' : taskStatus[task.status])
export const taskFailure = (task: BackgroundTaskOut) => taskErrorText(task.error_message, '处理失败，请回到原页面重试。')

export function taskLocation(task: BackgroundTaskOut) {
  if (!task.meeting_id) return
  const tab = task.task_type === 'speech_transcribe' ? 'audio' : task.task_type === 'allocation_suggest' ? 'projects' : undefined
  return { path: '/meetings/' + task.meeting_id, query: { tab, task: String(task.id) } }
}

// 只记住任务编号，刷新或返回时从服务端核对结果，录音和纪要正文不写入浏览器存储。
export function useBackgroundTask<K extends keyof TaskResults>(kind: K, meetingId?: number) {
  const storageKey = 'meeting-task:' + kind + ':' + meetingId
  const progress = ref(''), currentTask = shallowRef<BackgroundTaskOut>()
  let disposed = false
  onScopeDispose(() => { disposed = true })
  function resetProgress() {
    currentTask.value = undefined
    progress.value = ''
  }
  function pending() {
    const stored = meetingId && Number(safeSessionGet(storageKey))
    return stored || queue.value.tasks.find(t => t.meeting_id === meetingId && t.task_type === kind && taskActive(t))?.id
  }
  function forget(id: number) {
    if (meetingId && safeSessionGet(storageKey) === String(id)) safeSessionRemove(storageKey)
  }
  async function follow(input: number | BackgroundTaskOut): Promise<TaskResults[K] | undefined> {
    const id = typeof input === 'number' ? input : input.id
    currentTask.value = typeof input === 'number' ? undefined : input
    if (typeof input !== 'number') {
      if (meetingId) safeSessionSet(storageKey, String(id))
      ++queueChange.value
      progress.value = taskProgress(input)
    }
    while (!disposed) {
      let delay = pollingInterval
      try {
        const task = await getBackgroundTask<K>(id)
        if (disposed) return
        if (task.task_type !== kind || task.meeting_id !== (meetingId ?? null)) throw new Error('任务与当前页面不匹配，请从任务队列重新打开。')
        currentTask.value = task
        progress.value = taskProgress(task)
        if (!taskActive(task)) {
          ++queueChange.value
          if (task.status === 'failed') {
            forget(id)
            throw new Error(taskFailure(task))
          }
          if (!task.result) throw new Error('任务结果尚未读取，请重新打开任务。')
          return task.result
        }
      } catch (cause) {
        if (disposed) return
        if (!(cause instanceof ApiError) || (cause.httpStatus > 0 && cause.httpStatus < 500)) {
          if (cause instanceof ApiError && cause.httpStatus === 404) forget(id)
          throw cause
        }
        progress.value = '正在重新连接，后台任务仍可在队列中查看。'
        delay = 5000
      }
      await new Promise(resolve => setTimeout(resolve, delay))
    }
  }
  return { progress, currentTask, resetProgress, pending, follow, forget }
}
