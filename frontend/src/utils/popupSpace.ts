// 向下展开时先借用页面或弹窗内容区的滚动空间。控件在最后一行时，临时补齐可滚动的余量。
export function makePopupSpace(anchor: HTMLElement, desired: number) {
  const gap = () => Math.max(0, desired + 12 - (window.innerHeight - anchor.getBoundingClientRect().bottom))
  if (!gap()) return
  const modal = anchor.closest('dialog:modal')
  const containers: HTMLElement[] = []
  for (let p = anchor.parentElement; p && p !== modal && p !== document.body; p = p.parentElement) {
    if (/(auto|scroll)/.test(getComputedStyle(p).overflowY)) containers.push(p)
  }
  const page = document.scrollingElement as HTMLElement
  if (!modal && page) containers.push(page)
  const scroll = (container: HTMLElement) => {
    const top = container === page ? 0 : Math.max(0, container.getBoundingClientRect().top)
    const distance = Math.min(gap(), Math.max(0, anchor.getBoundingClientRect().top - top - 4))
    if (distance) container.scrollTop += distance
  }
  for (const container of containers) scroll(container)
  if (!gap() || !containers.length) return
  const container = containers[0], space = document.createElement('div')
  space.setAttribute('aria-hidden', 'true')
  space.style.height = gap() + 'px'
  const content = container === page ? document.body : container
  content.append(space)
  scroll(container)
  return space
}
