import { onBeforeUnmount, watch, type Ref } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { ask, askDraft } from './decisions'

export async function explainBusy() {
  await ask({ title: '正在处理中', message: '请稍候，处理完成后再试。', accept: '知道了', noticeOnly: true })
  return false
}

export function useDraftGuard(dirty: Readonly<Ref<boolean>>, busy: Readonly<Ref<boolean>>, save: () => Promise<boolean>) {
  async function mayLeave() {
    if (!dirty.value) return true
    if (busy.value) return explainBusy()
    const choice = await askDraft()
    if (choice === 'accept') return busy.value ? explainBusy() : save()
    return choice === 'discard'
  }
  onBeforeRouteLeave(mayLeave)
  onBeforeRouteUpdate((to, from) => to.path === from.path || mayLeave())

  // 刷新、关闭标签页只能触发浏览器原生确认，不能异步保存或自定义按钮。
  const warn = (event: BeforeUnloadEvent) => {
    event.preventDefault()
    event.returnValue = ''
  }
  watch(dirty, (value) => {
    if (value) window.addEventListener('beforeunload', warn)
    else window.removeEventListener('beforeunload', warn)
  }, { immediate: true, flush: 'sync' })
  onBeforeUnmount(() => window.removeEventListener('beforeunload', warn))
  return mayLeave
}
