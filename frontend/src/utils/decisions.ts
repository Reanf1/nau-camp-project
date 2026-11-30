import { shallowRef } from 'vue'

type Answer = 'accept' | 'discard' | 'cancel'
interface Decision {
  title: string
  message: string
  accept: string
  discard?: string
  cancel?: string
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

export function askDraft(exporting = false) {
  return ask({
    title: '有未保存的修改',
    message: exporting ? '选择此次导出使用的纪要版本。' : '离开之前，是否保存本次修改？',
    accept: exporting ? '先保存再导出' : '保存后离开',
    discard: exporting ? '导出上次已保存版本' : '放弃修改',
    cancel: '继续编辑',
  })
}
