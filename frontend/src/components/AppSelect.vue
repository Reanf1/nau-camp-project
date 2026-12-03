<script setup lang="ts" generic="T extends string | number | undefined">
import { computed, nextTick, onBeforeUnmount, ref, useId, watch } from 'vue'
import { makePopupSpace } from '../utils/popupSpace'

const props = defineProps<{
  modelValue?: T
  label: string
  placeholder?: string
  options: readonly { value: T; label: string; disabled?: boolean; title?: string }[]
  disabled?: boolean
  invalid?: boolean
  describedBy?: string
}>()
const emit = defineEmits<{ 'update:modelValue': [value: T]; change: [value: T] }>()
const trigger = ref<HTMLButtonElement>(), panel = ref<HTMLElement>()
const open = ref(false), inDialog = ref(false), active = ref(-1), listId = useId()
const position = ref({ top: '0px', left: '0px', minWidth: '0px', width: '0px', maxHeight: '240px' })
const selected = computed(() => props.options.findIndex(option => option.value === props.modelValue))

function place() {
  if (!trigger.value) return
  const rect = trigger.value.getBoundingClientRect()
  const top = rect.bottom + 4
  position.value = { top: top + 'px', left: rect.left + 'px', minWidth: rect.width + 'px', width: rect.width + 'px',
    maxHeight: Math.min(240, Math.max(0, window.innerHeight - top - 4)) + 'px' }
}
function reveal(index: number, opening = false) {
  active.value = index
  void nextTick(() => {
    const list = panel.value, item = list?.children[index] as HTMLElement | undefined
    if (!list) return
    // 从顶部能完整看到选中行时保留顶部留白，包括第一个禁用提示项。
    if (index === 0 || (opening && (selected.value === 0 || (item && item.offsetTop + item.offsetHeight <= list.clientHeight)))) {
      list.scrollTop = 0
      return
    }
    if (!item) return
    const padding = (list.children[0] as HTMLElement).offsetTop
    if (item.offsetTop < list.scrollTop + padding) list.scrollTop = Math.max(0, item.offsetTop - padding)
    else if (item.offsetTop + item.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = item.offsetTop + item.offsetHeight + padding - list.clientHeight
    }
  })
}
let space: HTMLElement | undefined
let opening = false
async function expand() {
  if (opening || !trigger.value || trigger.value.matches(':disabled')) return
  const button = trigger.value
  opening = true
  space = makePopupSpace(button, 160)
  await new Promise(requestAnimationFrame)
  opening = false
  if (trigger.value !== button || button.matches(':disabled')) { space?.remove(); return }
  // 原生模态框会让 body 中的兄弟元素不可交互。在框内使用同一固定面板的顶层弹出形式。
  inDialog.value = !!trigger.value.closest('dialog:modal')
  trigger.value.focus({ preventScroll: true })
  place()
  open.value = true
  active.value = selected.value >= 0 && !props.options[selected.value].disabled
    ? selected.value : props.options.findIndex(option => !option.disabled)
  await nextTick()
  if (!open.value) return
  if (inDialog.value) panel.value?.showPopover()
  reveal(active.value, true)
}
function choose(index: number) {
  const option = props.options[index]
  if (!option || option.disabled || trigger.value?.matches(':disabled')) return
  open.value = false
  if (option.value !== props.modelValue) {
    emit('update:modelValue', option.value)
    emit('change', option.value)
  }
}
function keydown(event: KeyboardEvent) {
  if (event.key === 'Tab') { open.value = false; return }
  if (event.key === 'Escape' && open.value) {
    event.preventDefault(); event.stopPropagation(); open.value = false
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(event.key)) return
  event.preventDefault()
  if (!open.value) { void expand(); return }
  if (event.key === 'Enter' || event.key === ' ') { choose(active.value); return }
  const direction = event.key === 'ArrowDown' ? 1 : -1
  for (let i = active.value + direction; i >= 0 && i < props.options.length; i += direction) {
    if (!props.options[i].disabled) { reveal(i); break }
  }
}
function outside(event: PointerEvent) {
  const target = event.target as Node
  if (!panel.value?.contains(target) && !trigger.value?.contains(target)) open.value = false
}
function stopListening() {
  space?.remove(); space = undefined
  document.removeEventListener('pointerdown', outside, true)
  window.removeEventListener('scroll', place, true)
  window.removeEventListener('resize', place)
}
watch(open, visible => {
  if (!visible) { stopListening(); return }
  document.addEventListener('pointerdown', outside, true)
  window.addEventListener('scroll', place, true)
  window.addEventListener('resize', place)
})
watch(() => props.disabled, disabled => { if (disabled) open.value = false })
onBeforeUnmount(stopListening)
</script>

<template>
  <button ref="trigger" type="button" class="app-select" role="combobox" :aria-label="label" aria-haspopup="listbox"
    :aria-controls="open ? listId : undefined" :aria-expanded="open" :aria-activedescendant="open && active >= 0 ? listId + '-' + active : undefined"
    :aria-invalid="invalid || undefined" :aria-describedby="describedBy" :title="options[selected]?.label" :disabled="disabled" @keydown="keydown" @click="open ? open = false : expand()">
    <span>{{ options[selected]?.label ?? placeholder ?? '请选择' }}</span>
  </button>
  <Teleport to="body" :disabled="inDialog">
    <div v-if="open" :id="listId" ref="panel" :popover="inDialog ? 'manual' : undefined" class="select-list" role="listbox" :aria-label="label" :style="position">
      <div v-for="(option, i) in options" :id="listId + '-' + i" :key="option.value ?? listId" role="option"
        :aria-selected="i === selected" :aria-disabled="!!option.disabled" :class="{ active: i === active }" :title="option.title || option.label"
        @pointermove="!option.disabled && (active = i)" @mousedown.prevent @click.prevent="choose(i)">{{ option.label }}</div>
    </div>
  </Teleport>
</template>
