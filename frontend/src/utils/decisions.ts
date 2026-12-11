import { shallowRef } from 'vue'

type Answer = 'accept' | 'discard' | 'cancel'
interface Decision {
  title: string
  message: string
  accept: string
  discard?: string
  cancel?: string
  noticeOnly?: boolean
  danger?: boolean
}

export const decision = shallowRef<Decision | null>(null)
let complete: ((answer: Answer) => void) | undefined

export function ask(options: Decision): Promise<Answer> {
  if (complete) return Promise.resolve('cancel')
  decision.value = options
  return new Promise(resolve => { complete = resolve })
}

export function answer(choice: Answer) {
  decision.value = null
  complete?.(choice)
  complete = undefined
}

export function askDraft(action: 'leave' | 'export' | 'summary' = 'leave') {
  if (action === 'summary') return ask({
    title: '有未保存的修改',
    message: '选择重新生成摘要时使用的事项版本。基于上次已保存内容继续时，未保存的卡片修改将留在草稿中。',
    accept: '先保存再继续', discard: '基于上次已保存内容继续', cancel: '继续编辑',
  })
  const exporting = action === 'export'
  return ask({
    title: '有未保存的修改',
    message: exporting ? '选择此次导出使用的纪要版本。' : '离开之前，是否保存本次修改？',
    accept: exporting ? '先保存再导出' : '保存后离开',
    discard: exporting ? '导出上次已保存版本' : '放弃修改',
    cancel: '继续编辑',
  })
}

// 导出与生成摘要都读取已保存版本，保存失败时留在草稿中。
export async function useSavedMinutes(action: 'export' | 'summary', dirty: boolean, save: () => Promise<boolean>) {
  if (!dirty) return true
  const choice = await askDraft(action)
  return choice === 'accept' ? save() : choice === 'discard'
}
