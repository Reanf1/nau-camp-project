// 原生 dialog 的遮罩会把事件目标指向 dialog 本身，顶层月历还可能伸出它的矩形。
export function containsPointer(element: Element, event: MouseEvent) {
  const { left, top, right, bottom } = element.getBoundingClientRect()
  return event.clientX >= left && event.clientX < right && event.clientY >= top && event.clientY < bottom
}

export function isBackdropPointer(dialog: HTMLDialogElement | undefined, event: MouseEvent) {
  if (!dialog || event.target !== dialog || containsPointer(dialog, event)) return false
  const picker = dialog.querySelector('.hour-panel:popover-open')
  return !picker || !containsPointer(picker, event)
}
