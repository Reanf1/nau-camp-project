<script setup lang="ts">
import { computed, inject, nextTick, ref } from 'vue'
import { ApiError, errorText } from '../api/client'
import { createMeeting, extractMeetingMetadata, updateMeeting } from '../api/stage1'
import type { Meeting, MeetingFields } from '../types/stage1'
import { askDraft } from '../utils/decisions'
import { meetingParts, serverFieldErrors, validateMeeting, type FieldErrors } from '../utils/meetingForm'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'
import AudioProofreadPanel from './AudioProofreadPanel.vue'
import AppDialog from './AppDialog.vue'
import DateTimeHourPicker from './DateTimeHourPicker.vue'
import TranscriptInput from './TranscriptInput.vue'

const props = defineProps<{ meeting?: Meeting; defaultProjectId?: number }>()
const emit = defineEmits<{ close: []; saved: [meeting: Meeting, next: 'close' | 'open' | 'generate'] }>()
const initial = props.meeting
const title = ref(initial?.title ?? ''), date = ref(meetingParts(initial).meeting_date), hour = ref(meetingParts(initial).meeting_hour)
const participants = ref(initial?.participants.join('、') ?? ''), source = ref(newTranscript())
let lastExtractedParticipants: string | undefined
const audioPanel = ref<InstanceType<typeof AudioProofreadPanel>>()
const limits = inject(limitsKey)
const errors = ref<FieldErrors>({}), failure = ref(''), saving = ref(false), extracting = ref(false), fieldset = ref<HTMLFieldSetElement>()
const busy = computed(() => saving.value || extracting.value || source.value.reading || !!audioPanel.value?.busy)
const actionsDisabled = computed(() => busy.value || (source.value.mode === 'audio' && !audioPanel.value?.ready))
const notice = ref('')
const fields = computed<MeetingFields>(() => ({
  title: title.value.trim(), meeting_date: date.value, meeting_hour: hour.value,
  participants: [...new Set(participants.value.split(/[、,，;；\n]/).map(name => name.trim()).filter(Boolean))],
}))
// 编辑主题仅提交确实改过的字段，避免覆盖另一窗口刚回填的参会人。
const changes = computed(() => Object.fromEntries(Object.entries(fields.value).filter(([key, value]) =>
  !initial || JSON.stringify(({ ...initial, ...meetingParts(initial) })[key as keyof MeetingFields]) !== JSON.stringify(value))))
const dirty = computed(() => initial ? Object.keys(changes.value).length > 0 :
  Boolean(title.value || date.value || hour.value || participants.value || source.value.text || source.value.file || audioPanel.value?.hasFile))

async function focusInvalid() {
  await nextTick()
  fieldset.value?.querySelector<HTMLElement>('[aria-invalid="true"]')?.focus()
}
function clearSourceError() {
  delete errors.value.transcript
  failure.value = ''; notice.value = ''
}
function editedSource() {
  // 三种输入都以当前可见的校对稿建会；录音额外携带绑定和校对信息。
  if (source.value.mode === 'audio') return audioPanel.value?.draftProof()
  return validatedSource(source.value, limits?.value?.t1_max_chars, limits?.value?.max_doc_upload_mb)
}
async function extract() {
  if (initial || actionsDisabled.value) return
  clearSourceError()
  extracting.value = true
  try {
    const transcript = editedSource()
    if (!transcript) return
    const result = await extractMeetingMetadata({ raw_text: transcript.raw_text })
    if (result.title) { title.value = result.title; delete errors.value.title }
    if (result.meeting_date) { date.value = result.meeting_date; delete errors.value.meeting_date }
    if (result.meeting_hour) { hour.value = result.meeting_hour; delete errors.value.meeting_hour }
    // 原文改回匿名署名后撤回旧的自动名单，保留用户自行填写的姓名。
    if (result.participants.length || participants.value === lastExtractedParticipants) {
      lastExtractedParticipants = result.participants.join('、')
      participants.value = lastExtractedParticipants
      delete errors.value.participants
    }
    notice.value = '已提取，可继续修改'
  } catch (cause) {
    if (cause instanceof ApiError) failure.value = errorText(cause)
    else errors.value.transcript = errorText(cause)
  } finally { extracting.value = false }
}

async function submit(next: 'close' | 'open' | 'generate') {
  if (busy.value) return false
  failure.value = ''; notice.value = ''
  errors.value = validateMeeting(fields.value)
  let transcript
  if (!initial) {
    try { transcript = editedSource() }
    catch (cause) { errors.value.transcript = errorText(cause) }
  }
  if (Object.keys(errors.value).length || (!initial && !transcript)) { await focusInvalid(); return false }
  saving.value = true
  try {
    const metadata = { ...fields.value, project_id: props.defaultProjectId }
    const meeting = initial
      ? (dirty.value ? await updateMeeting(initial.id, changes.value) : initial)
      : await createMeeting(transcript!, metadata)
    emit('saved', meeting, next)
    return true
  } catch (cause) {
    if (cause instanceof ApiError && cause.code === 42200) errors.value = serverFieldErrors(cause.data)
    if (cause instanceof ApiError && cause.code === 42210 && !initial) errors.value.transcript = '会议原文不能为空'
    if (!Object.keys(errors.value).length) failure.value = errorText(cause)
    return false
  } finally {
    saving.value = false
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
  <AppDialog :title="initial ? '编辑主题' : '新建会议'" :wide="!initial" @cancel="close">
    <fieldset ref="fieldset" :disabled="busy" class="meeting-fields">
      <fieldset>
        <label><span class="meeting-field-title">会议主题 <b class="required">*</b></span>
          <input v-model="title" required aria-label="会议主题" :aria-invalid="!!errors.title" @input="delete errors.title" />
          <span v-if="errors.title" class="field-error">{{ errors.title }}</span>
        </label>
        <div class="meeting-time">
          <span class="meeting-field-title">会议时间 <b class="required">*</b></span>
          <DateTimeHourPicker v-model:date="date" v-model:hour="hour" :invalid="!!(errors.meeting_date || errors.meeting_hour)"
            @update:date="delete errors.meeting_date" @update:hour="delete errors.meeting_hour" />
          <span v-if="errors.meeting_date || errors.meeting_hour" class="field-error">{{ errors.meeting_date || errors.meeting_hour }}</span>
        </div>
        <label><span class="meeting-field-title">参会人</span> <small>选填</small>
          <input v-model="participants" aria-label="参会人" placeholder="多位姓名用顿号或逗号分隔" :aria-invalid="!!errors.participants" @input="delete errors.participants" />
          <span v-if="errors.participants" class="field-error">{{ errors.participants }}</span>
        </label>
      </fieldset>
      <TranscriptInput v-if="!initial" v-model="source" :error="errors.transcript" @clear="clearSourceError">
        <template #audio><AudioProofreadPanel ref="audioPanel" /></template>
      </TranscriptInput>
    </fieldset>
    <p v-if="notice" role="status" class="notice success">{{ notice }}</p>
    <p v-if="failure" role="alert" class="notice error">{{ failure }}</p>
    <template #actions>
      <button :disabled="busy" @click="close">取消</button>
      <button v-if="initial" class="primary" :disabled="busy" @click="submit('close')">保存会议信息</button>
      <template v-else>
        <button :disabled="actionsDisabled" @click="extract">{{ extracting ? '提取中…' : '提取信息' }}</button>
        <button :disabled="actionsDisabled" @click="submit('open')">仅创建会议</button>
        <button class="primary" :disabled="actionsDisabled" @click="submit('generate')">{{ saving ? '正在创建…' : '创建并生成纪要' }}</button>
      </template>
    </template>
  </AppDialog>
</template>
