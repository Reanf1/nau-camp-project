<script setup lang="ts">
import { computed, inject, nextTick, ref } from 'vue'
import { ApiError, errorText } from '../api/client'
import { createMeeting, updateMeeting } from '../api/stage1'
import type { Meeting, MeetingFields } from '../types/stage1'
import { askDraft } from '../utils/decisions'
import { hours, serverFieldErrors, validateMeeting, type FieldErrors } from '../utils/meetingForm'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'
import AppDialog from './AppDialog.vue'
import TranscriptInput from './TranscriptInput.vue'

const props = defineProps<{ meeting?: Meeting }>()
const emit = defineEmits<{ close: []; saved: [meeting: Meeting, next: 'close' | 'open' | 'generate'] }>()
const initial = props.meeting
const title = ref(initial?.title ?? ''), date = ref(initial?.meeting_date ?? ''), hour = ref(initial?.meeting_hour ?? '')
const participants = ref(initial?.participants.join('、') ?? ''), source = ref(newTranscript())
const limits = inject(limitsKey)
const errors = ref<FieldErrors>({}), failure = ref(''), busy = ref(false), fieldset = ref<HTMLFieldSetElement>()
const fields = computed<MeetingFields>(() => ({
  title: title.value.trim(), meeting_date: date.value, meeting_hour: hour.value,
  participants: [...new Set(participants.value.split(/[、,，;；\n]/).map(name => name.trim()).filter(Boolean))],
}))
// 编辑会议仅提交确实改过的字段，避免覆盖另一窗口刚回填的参会人。
const changes = computed(() => Object.fromEntries(Object.entries(fields.value).filter(([key, value]) =>
  !initial || JSON.stringify(initial[key as keyof MeetingFields]) !== JSON.stringify(value))))
const dirty = computed(() => initial ? Object.keys(changes.value).length > 0 :
  Boolean(title.value || date.value || hour.value || participants.value || source.value.text || source.value.file))

async function focusInvalid() {
  await nextTick()
  fieldset.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
}
async function submit(next: 'close' | 'open' | 'generate') {
  if (busy.value) return false
  failure.value = ''
  errors.value = validateMeeting(fields.value)
  let transcript
  if (!initial) {
    try { transcript = validatedSource(source.value, limits?.value?.t1_max_chars) }
    catch (cause) { errors.value.transcript = errorText(cause) }
  }
  if (Object.keys(errors.value).length) { await focusInvalid(); return false }
  busy.value = true
  try {
    const meeting = initial
      ? (dirty.value ? await updateMeeting(initial.id, changes.value) : initial)
      : await createMeeting(transcript!, fields.value)
    emit('saved', meeting, next)
    return true
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 42200) errors.value = serverFieldErrors(cause.data)
    if (cause instanceof ApiError && cause.code === 42210 && !initial) errors.value.transcript = '会议原文不能为空'
    failure.value = errorText(cause)
    return false
  } finally {
    busy.value = false
    if (Object.keys(errors.value).length) await focusInvalid()
  }
}
async function close() {
  if (busy.value) return
  if (dirty.value) {
    const choice = await askDraft()
    if (choice === 'cancel') return
    if (choice === 'accept') { await submit('close'); return }
  }
  emit('close')
}
defineExpose({ dirty, busy, save: () => submit('close') })
</script>

<template>
  <AppDialog :title="initial ? '编辑会议' : '新建会议'" @cancel="close">
    <fieldset ref="fieldset" :disabled="busy" class="meeting-fields">
      <label>会议主题 <b class="required">*</b>
        <input v-model="title" required aria-label="会议主题" :aria-invalid="!!errors.title" @input="delete errors.title" />
        <span v-if="errors.title" class="field-error">{{ errors.title }}</span>
      </label>
      <div class="field-grid meeting-time">
        <label>会议日期 <b class="required">*</b>
          <input v-model="date" required type="date" aria-label="会议日期" :aria-invalid="!!errors.meeting_date" @input="delete errors.meeting_date" />
          <span v-if="errors.meeting_date" class="field-error">{{ errors.meeting_date }}</span>
        </label>
        <label>会议时间 <b class="required">*</b>
          <select v-model="hour" required aria-label="会议时间" :aria-invalid="!!errors.meeting_hour" @change="delete errors.meeting_hour">
            <option disabled value="">选择整点</option><option v-for="value in hours" :key="value">{{ value }}</option>
          </select>
          <span v-if="errors.meeting_hour" class="field-error">{{ errors.meeting_hour }}</span>
        </label>
      </div>
      <label>参会人 <small>选填</small>
        <input v-model="participants" aria-label="参会人" placeholder="多位姓名用顿号或逗号分隔" :aria-invalid="!!errors.participants" @input="delete errors.participants" />
        <span v-if="errors.participants" class="field-error">{{ errors.participants }}</span>
      </label>
      <TranscriptInput v-if="!initial" v-model="source" :error="errors.transcript" @input="delete errors.transcript" @change="delete errors.transcript" />
    </fieldset>
    <p v-if="failure" role="alert" class="notice error">{{ failure }}</p>
    <div class="dialog-actions">
      <button :disabled="busy" @click="close">取消</button>
      <button v-if="initial" class="primary" :disabled="busy" @click="submit('close')">保存会议信息</button>
      <template v-else>
        <button :disabled="busy || source.reading" @click="submit('open')">仅创建会议</button>
        <button class="primary" :disabled="busy || source.reading" @click="submit('generate')">{{ busy ? '正在创建…' : '创建并生成纪要' }}</button>
      </template>
    </div>
  </AppDialog>
</template>
