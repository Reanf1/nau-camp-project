<script setup lang="ts">
import { computed, inject, nextTick, ref, shallowRef } from 'vue'
import { ApiError, errorText } from '../api/client'
import { createMeeting, extractMeetingMetadata, generateMinutes, getMeeting, updateMeeting } from '../api/stage1'
import type { Meeting, MeetingEdit, MeetingFields } from '../types/stage1'
import { askDraft } from '../utils/decisions'
import { queueChange } from '../utils/backgroundTasks'
import { notifyMinutesChanged } from '../utils/minutesSync'
import { meetingChanges, meetingParts, meetingTime, participantNames, serverFieldErrors, validateMeeting, type FieldErrors } from '../utils/meetingForm'
import { limitsKey, newTranscript, validatedSource } from '../utils/transcript'
import AudioProofreadPanel from './AudioProofreadPanel.vue'
import AppDialog from './AppDialog.vue'
import DateTimeHourPicker from './DateTimeHourPicker.vue'
import TranscriptInput from './TranscriptInput.vue'

const props = defineProps<{ meeting?: Meeting; defaultProjectId?: number }>()
const emit = defineEmits<{
  close: []
  reviewed: [meeting: Meeting]
  saved: [meeting: Meeting, next: 'close' | 'open' | 'generate', taskId?: number]
}>()
const initial = props.meeting && { ...props.meeting, participants: [...props.meeting.participants] }
const initialTime = meetingParts(initial)
const reviewed = shallowRef<Meeting>(), retryReview = ref(false)
const created = ref<Meeting>()
const title = ref(initial?.title ?? ''), date = ref(initialTime.meeting_date), hour = ref(initialTime.meeting_hour)
const participants = ref(initial?.participants.join('、') ?? ''), source = ref(newTranscript())
let lastExtractedParticipants: string | undefined
const audioPanel = ref<InstanceType<typeof AudioProofreadPanel>>()
const limits = inject(limitsKey)
const errors = ref<FieldErrors>({}), failure = ref(''), saving = ref(false), extracting = ref(false), fieldset = ref<HTMLFieldSetElement>()
const busy = computed(() => saving.value || extracting.value || source.value.reading || !!audioPanel.value?.busy)
const actionsDisabled = computed(() => busy.value || (source.value.mode === 'audio' && !audioPanel.value?.ready))
const notice = ref('')
const extractedTime = ref<ReturnType<typeof meetingParts>>()
function adoptTime() {
  if (!extractedTime.value) return
  const { meeting_date, meeting_hour } = extractedTime.value
  if (meeting_date) { date.value = meeting_date; delete errors.value.meeting_date }
  if (meeting_hour) { hour.value = meeting_hour; delete errors.value.meeting_hour }
  extractedTime.value = undefined
  notice.value = '已采用原文提取的会议时间。'
}
const fields = computed<Required<MeetingFields>>(() => ({
  title: title.value.trim(), meeting_date: date.value, meeting_hour: hour.value,
  participants: participantNames(participants.value.split(/[、,，;；\n]/)),
}))
const changes = computed<MeetingEdit>(() => initial ? meetingChanges(reviewed.value ?? initial, fields.value) : {})
const dirty = computed(() => initial ? Object.keys(changes.value).length > 0 : (!created.value || saving.value) &&
  Boolean(title.value || date.value || hour.value || participants.value || source.value.text || source.value.file || audioPanel.value?.hasFile))

async function focusInvalid() {
  await nextTick()
  const fields = fieldset.value
  if (!fields) return
  const visible = (selector: string) => Array.from(fields.querySelectorAll<HTMLElement>(selector)).find(el => el.getClientRects().length)
  visible('[aria-invalid="true"]')?.focus({ preventScroll: true })
  visible('.field-error')?.scrollIntoView({ block: 'center' })
}
function clearSourceError() {
  delete errors.value.transcript
  failure.value = ''; notice.value = ''; extractedTime.value = undefined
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
    if (!title.value.trim() && result.title) { title.value = result.title; delete errors.value.title }
    const time = meetingParts(result)
    // 日期和时分一起核对，避免把原文中的另一场会议时间拼入手填日期。
    if ((date.value && time.meeting_date && date.value !== time.meeting_date) ||
        (hour.value && time.meeting_hour && hour.value !== time.meeting_hour)) extractedTime.value = time
    else {
      if (!date.value && time.meeting_date) { date.value = time.meeting_date; delete errors.value.meeting_date }
      if (!hour.value && time.meeting_hour) { hour.value = time.meeting_hour; delete errors.value.meeting_hour }
    }
    // 原文改回匿名署名后撤回旧的自动名单，保留用户自行填写的姓名。
    if (!participants.value.trim() || participants.value === lastExtractedParticipants) {
      lastExtractedParticipants = result.participants.join('、')
      participants.value = lastExtractedParticipants
      delete errors.value.participants
    }
    notice.value = '已核对原文信息，可继续修改。'
  } catch (cause) {
    if (cause instanceof ApiError) failure.value = errorText(cause)
    else errors.value.transcript = errorText(cause)
  } finally {
    extracting.value = false
    if (errors.value.transcript) await focusInvalid()
  }
}

async function reviewMeeting(current?: Meeting) {
  if (!initial) return
  saving.value = true
  try {
    const fresh = current?.id === initial.id ? current : await getMeeting(initial.id)
    const edits = changes.value, time = meetingParts(fresh)
    // 仅同步未改动的字段，手填名单保持原样，由用户核对后自行合并。
    if (edits.title === undefined) title.value = fresh.title
    if (edits.meeting_date === undefined) date.value = time.meeting_date
    if (edits.meeting_hour === undefined) hour.value = time.meeting_hour
    if (edits.participants === undefined) participants.value = fresh.participants.join('、')
    reviewed.value = fresh
    retryReview.value = false
    failure.value = '会议信息已在其他地方更新。已保留你的修改，请核对最新内容后再保存。'
    emit('reviewed', fresh)
  } catch {
    retryReview.value = true
    failure.value = '会议信息已更新，暂时无法读取最新内容。已保留你的修改，请重新读取。'
  } finally {
    saving.value = false
  }
}

async function submit(next: 'close' | 'open' | 'generate') {
  if (busy.value || retryReview.value) return false
  failure.value = ''; notice.value = ''; extractedTime.value = undefined
  errors.value = validateMeeting(fields.value)
  let transcript
  if (!initial && !created.value) {
    try { transcript = editedSource() }
    catch (cause) { errors.value.transcript = errorText(cause) }
  }
  if (Object.keys(errors.value).length || (!initial && !created.value && !transcript)) { await focusInvalid(); return false }
  saving.value = true
  try {
    if (initial) {
      const meeting = dirty.value ? await updateMeeting(initial.id, changes.value) : reviewed.value ?? initial
      if (dirty.value) notifyMinutesChanged()
      emit('saved', meeting, next)
    } else {
      // 建会和入队是两个独立请求。入队失败时复用已建会议，只重试生成。
      const meeting = created.value ?? await createMeeting(transcript!, { ...fields.value, project_id: props.defaultProjectId })
      created.value = meeting
      if (next === 'generate') {
        const task = await generateMinutes(meeting.id, { mode: 'ensure' })
        ++queueChange.value
        emit('saved', meeting, next, task.id)
      } else emit('saved', meeting, next)
    }
    return true
  } catch (cause) {
    if (initial && cause instanceof ApiError && cause.code === 40901) {
      await reviewMeeting((cause.data as { meeting?: Meeting } | null)?.meeting)
      return false
    }
    if (created.value) {
      failure.value = '会议已创建，纪要生成未能入队。' + errorText(cause)
      return false
    }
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
  if (created.value) { emit('saved', created.value, 'close'); return }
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
  <AppDialog :title="initial ? '编辑主题' : '新建会议'" :wide="!initial" :close-disabled="busy" @cancel="close">
    <fieldset ref="fieldset" :disabled="busy || !!created" class="meeting-fields">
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
      <section v-if="reviewed && !retryReview">
        <h3 class="meeting-field-title">最新会议信息</h3>
        <dl class="action-meta">
          <div><dt>会议主题</dt><dd>{{ reviewed.title }}</dd></div>
          <div><dt>会议时间</dt><dd>{{ meetingTime(reviewed) }}</dd></div>
          <div><dt>参会人</dt><dd>{{ reviewed.participants.join('、') || '未填写' }}</dd></div>
        </dl>
      </section>
    </fieldset>
    <template #feedback>
      <p v-if="failure" role="alert" class="dialog-feedback notice error">{{ failure }}
        <button v-if="retryReview" type="button" :disabled="busy" @click="reviewMeeting()">重新读取会议信息</button></p>
      <p v-else-if="extractedTime" role="status" class="dialog-feedback notice amber">已保留所填会议时间。原文提取的时间为 {{ meetingTime(extractedTime) }}。
        <button type="button" :disabled="busy" @click="adoptTime">采用提取时间</button></p>
      <p v-else-if="notice" role="status" class="dialog-feedback notice success">{{ notice }}</p>
    </template>
    <template #actions>
      <button :disabled="busy" @click="close">取消</button>
      <button v-if="initial" class="primary" :disabled="busy || retryReview" @click="submit('close')">保存会议信息</button>
      <template v-else>
        <button v-if="!created" :disabled="actionsDisabled" @click="extract">{{ extracting ? '提取中…' : '提取信息' }}</button>
        <button :disabled="actionsDisabled" @click="submit('open')">{{ created ? '打开会议' : '仅创建会议' }}</button>
        <button class="primary" :disabled="actionsDisabled" @click="submit('generate')">{{ saving ? (created ? '正在提交生成任务…' : '正在创建…') : created ? '重试生成纪要' : '创建并生成纪要' }}</button>
      </template>
    </template>
  </AppDialog>
</template>
