<script setup lang="ts">
import { computed, onBeforeUnmount, ref, useId, watch } from 'vue'
import { makePopupSpace } from '../utils/popupSpace'
import { containsPointer } from '../utils/dialogPointer'
import { calendarDate, calendarDays, currentMeetingTime, hours, minutes, meetingTime, parseMeetingDate, parseMeetingHour } from '../utils/meetingForm'

defineProps<{ invalid?: boolean }>()
const date = defineModel<string>('date', { required: true })
const hour = defineModel<string>('hour', { required: true })
const field = ref<HTMLElement>(), panel = ref<HTMLElement>(), trigger = ref<HTMLButtonElement>()
const dateInput = ref<HTMLInputElement>(), hourInput = ref<HTMLInputElement>()
const id = useId(), open = ref(false), tab = ref<'date' | 'hour' | 'minute'>('date')
const dateText = ref(''), hourText = ref(''), month = ref(new Date()), hint = ref('')
const days = computed(() => calendarDays(month.value))
const display = computed(() => meetingTime({ meeting_date: date.value, meeting_hour: hour.value }))

// 两个面板都从输入框下方展开，可用高度不足时在浮层内滚动。
function position() {
  if (!open.value || !field.value || !panel.value) return
  const box = field.value.getBoundingClientRect(), popup = panel.value
  popup.style.maxHeight = Math.max(0, window.innerHeight - box.bottom - 12) + 'px'
  popup.style.left = Math.max(8, Math.min(box.left, window.innerWidth - popup.offsetWidth - 8)) + 'px'
  popup.style.top = (box.bottom + 4) + 'px'
}
let space: HTMLElement | undefined
let opening = false
async function toggle() {
  if (open.value) { close(); return }
  if (!field.value || opening) return
  const anchor = field.value
  opening = true
  space = makePopupSpace(anchor, 300)
  await new Promise(requestAnimationFrame)
  opening = false
  if (field.value !== anchor || trigger.value?.matches(':disabled')) { space?.remove(); return }
  dateText.value = date.value
  hourText.value = hour.value
  month.value = parseMeetingDate(date.value || currentMeetingTime().meeting_date) ?? new Date()
  tab.value = 'date'
  hint.value = ''
  panel.value?.showPopover()
  open.value = true
  position()
  dateInput.value?.focus({ preventScroll: true })
}
function close(restoreFocus = true) {
  panel.value?.hidePopover()
  open.value = false
  if (restoreFocus) trigger.value?.focus({ preventScroll: true })
}
// 浮层和触发框共同组成一个控件，切换日期、时分或手输时均保持打开。
function outsidePress(event: PointerEvent) {
  const path = event.composedPath()
  if (!field.value || !panel.value || path.includes(field.value) || path.includes(panel.value)) return
  if (event.target === field.value.closest('dialog') && containsPointer(panel.value, event)) return
  close(false)
}
function escape(event: KeyboardEvent) {
  if (event.key !== 'Escape') return
  if (event.target instanceof Element && event.target.closest('dialog') !== field.value?.closest('dialog')) return
  event.preventDefault()
  event.stopPropagation()
  close()
}
function clear() {
  date.value = ''; hour.value = ''
  close()
}
function navigate(offset: number) {
  const next = new Date(month.value)
  next.setDate(1)
  next.setMonth(next.getMonth() + offset)
  if (next.getFullYear() >= 1 && next.getFullYear() <= 9999) month.value = next
}
function pickDate(value: string) {
  dateText.value = value
  const parsed = parseMeetingDate(value)
  if (parsed) month.value = parsed
  hint.value = ''
}
function pickTime(value: string) {
  const [h, m] = (parseMeetingHour(hourText.value) ?? '00:00').split(':')
  if (tab.value === 'hour') { hourText.value = value + ':' + m; tab.value = 'minute' }
  else hourText.value = h + ':' + value
  hint.value = ''
}
function now() {
  const current = currentMeetingTime()
  pickDate(current.meeting_date); hourText.value = current.meeting_hour
}
function confirm() {
  const parsed = parseMeetingDate(dateText.value.trim()), chosenHour = parseMeetingHour(hourText.value)
  if (!parsed || !chosenHour) {
    hint.value = !parsed ? '请输入有效日期，例如 2026-12-01' : '请输入有效时间，例如 15:30'
    const input = !parsed ? dateInput : hourInput
    input.value?.focus()
    return
  }
  date.value = calendarDate(parsed); hour.value = chosenHour
  close()
}
function stopTracking() {
  space?.remove(); space = undefined
  document.removeEventListener('pointerdown', outsidePress, true)
  document.removeEventListener('keydown', escape, true)
  window.removeEventListener('resize', position)
  window.removeEventListener('scroll', position, true)
}
watch(open, visible => {
  if (!visible) { stopTracking(); return }
  document.addEventListener('pointerdown', outsidePress, true)
  document.addEventListener('keydown', escape, true)
  window.addEventListener('resize', position)
  window.addEventListener('scroll', position, true)
})
onBeforeUnmount(stopTracking)
</script>

<template>
  <div ref="field" class="hour-picker">
    <div class="hour-field">
      <button ref="trigger" type="button" class="hour-trigger" aria-haspopup="dialog" :aria-controls="id"
        :aria-expanded="open" :aria-invalid="!!invalid" :aria-label="'会议时间，' + (display || '请选择日期和时间')"
        @click="toggle"><span aria-hidden="true">◷</span>{{ display || '请选择日期和时间' }}</button>
      <button v-if="display" type="button" class="hour-clear" aria-label="清空会议时间" @click="clear">×</button>
    </div>
    <div :id="id" ref="panel" popover="manual" role="dialog" aria-label="选择会议日期和时间" class="hour-panel">
      <div class="picker-inputs">
        <input ref="dateInput" :value="dateText" aria-label="会议日期" placeholder="年-月-日"
          @focus="tab = 'date'" @click="tab = 'date'" @input="pickDate(($event.target as HTMLInputElement).value)" @keydown.enter.prevent="confirm" />
        <input ref="hourInput" v-model="hourText" aria-label="会议时分" placeholder="如 23:34"
          @focus="tab = 'hour'" @click="tab = 'hour'" @input="hint = ''" @keydown.enter.prevent="confirm" />
      </div>
      <div class="picker-body">
        <template v-if="tab === 'date'">
          <div class="month-nav">
            <button type="button" aria-label="上一年" @click="navigate(-12)">«</button>
            <button type="button" aria-label="上一月" @click="navigate(-1)">‹</button>
            <strong aria-live="polite">{{ month.getFullYear() }} 年 {{ month.getMonth() + 1 }} 月</strong>
            <button type="button" aria-label="下一月" @click="navigate(1)">›</button>
            <button type="button" aria-label="下一年" @click="navigate(12)">»</button>
          </div>
          <div class="calendar-grid">
            <span v-for="weekday in '日一二三四五六'" :key="weekday">{{ weekday }}</span>
            <button v-for="day in days" :key="day.value" type="button" :class="{ adjacent: !day.inMonth }"
              :aria-label="day.value" :aria-pressed="dateText === day.value" :disabled="!parseMeetingDate(day.value)"
              @click="pickDate(day.value); tab = 'hour'">{{ day.day }}</button>
          </div>
        </template>
        <template v-else>
          <div class="time-steps"><button type="button" :aria-pressed="tab === 'hour'" @click="tab = 'hour'">小时</button>
            <button type="button" :aria-pressed="tab === 'minute'" @click="tab = 'minute'">分钟</button></div>
          <div class="hours-grid"><button v-for="value in tab === 'hour' ? hours : minutes" :key="tab + value" type="button"
            :aria-label="value + (tab === 'hour' ? ' 时' : ' 分')" :aria-pressed="value === hourText.split(':')[tab === 'hour' ? 0 : 1]"
            @click="pickTime(value)">{{ value }}</button></div>
        </template>
      </div>
      <p v-if="hint" class="field-error" role="alert">{{ hint }}</p>
      <div class="picker-actions"><button type="button" class="quiet" @click="now">此刻</button>
        <button type="button" class="primary" @click="confirm">确定</button></div>
    </div>
  </div>
</template>

<style scoped>
.hour-picker { position: relative; margin-top: .32rem; }
.hour-field { display: flex; align-items: center; position: relative; }
.hour-trigger { width: 100%; min-height: 2.55rem; justify-content: flex-start; gap: .6rem; padding-right: 2.5rem; background: #fffefa; }
.hour-clear { position: absolute; right: .35rem; min-height: 1.9rem; width: 1.9rem; padding: 0; background: transparent; border: 0; }
.hour-panel { position: fixed; inset: auto; margin: 0; z-index: 1; width: min(21rem, calc(100vw - 1rem)); overflow: auto; overscroll-behavior: contain;
  padding: .7rem; border: 1px solid var(--line); border-radius: .4rem; color: var(--ink); background: var(--paper); box-shadow: 0 6px 22px #173d3329; }
.hour-panel:popover-open { display: flex; flex-direction: column; height: 24.5rem; }
.picker-body { flex: 1; min-height: 6.5rem; overflow-y: auto; overscroll-behavior: contain; }
.picker-inputs, .picker-actions, .hour-panel .field-error { flex: none; }
.picker-inputs { display: grid; grid-template-columns: 1.2fr 1fr; gap: .55rem; }
.picker-inputs input { min-height: 2rem; padding: .35rem .55rem; font-size: .85rem; }
.month-nav, .picker-actions { display: flex; align-items: center; gap: .15rem; }
.month-nav { margin-block: .5rem; }
.month-nav strong { flex: 1; text-align: center; font-size: .95rem; }
.month-nav button, .calendar-grid button, .hours-grid button { min-height: 2rem; padding: .25rem; background: transparent; border: 0; }
.month-nav button { width: 1.8rem; font-size: 1.15rem; }
.calendar-grid, .hours-grid { display: grid; text-align: center; gap: .1rem; }
.calendar-grid { grid-template-columns: repeat(7, 1fr); }
.calendar-grid span { padding-block: .35rem; color: var(--muted); font-size: .8rem; border-bottom: 1px solid var(--line); }
.calendar-grid button { width: 2rem; justify-self: center; border-radius: 50%; }
.calendar-grid .adjacent { color: #77837a; }
.time-steps { display: flex; gap: .35rem; margin-top: .5rem; }
.hours-grid { grid-template-columns: repeat(6, 1fr); margin-top: .6rem; }
.hour-panel button[aria-pressed="true"] { color: white; background: var(--ink); }
.picker-actions { justify-content: flex-end; margin-top: .5rem; padding-top: .5rem; border-top: 1px solid var(--line); }
.picker-actions button { min-height: 1.9rem; }
</style>
