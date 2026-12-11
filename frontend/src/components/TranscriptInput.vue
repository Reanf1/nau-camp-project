<script setup lang="ts">
import { computed, inject, nextTick, ref, watch } from 'vue'
import { activeText, limitsKey, readTranscriptFile, type TranscriptForm } from '../utils/transcript'
import { parseDocument } from '../api/stage1'
import { ApiError, errorText } from '../api/client'
import { codepoints } from '../utils/codepoint'

const props = defineProps<{ error?: string; changeMode?: (mode: TranscriptForm['mode']) => Promise<boolean> }>()
const emit = defineEmits<{ clear: [] }>()
const form = defineModel<TranscriptForm>({ required: true })
const limits = inject(limitsKey)
const text = computed({
  get: () => activeText(form.value),
  set: value => { if (form.value.mode === 'file') form.value.fileText = value; else form.value.text = value },
})
const count = computed(() => codepoints(text.value).length)
const overflow = computed(() => limits?.value && count.value > limits.value.t1_max_chars)
const fieldError = computed(() => (form.value.mode === 'file' && form.value.fileError) ||
  (overflow.value && form.value.mode !== 'audio' ? '原文超过字数上限，请缩短后重试' : props.error))
async function switchMode(mode: TranscriptForm['mode']) {
  if (form.value.mode === mode) return
  if (props.changeMode) {
    if (!await props.changeMode(mode)) return
  } else form.value.mode = mode
  emit('clear')
}
const root = ref<HTMLElement>()
const fileInput = ref<HTMLInputElement>()
// 丢弃文档草稿后，同一个文件也可以再次触发选择。
watch([() => form.value.file, () => props.error], ([file, error]) => {
  if (fileInput.value && (!file || error)) fileInput.value.value = ''
})
async function focusInput() {
  await nextTick()
  root.value?.querySelector<HTMLElement>(form.value.mode === 'text' ? 'textarea' : 'input[type=file]')?.focus()
}
defineExpose({ focusInput })
async function selectFile(event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0] ?? null
  emit('clear')
  Object.assign(form.value, { file, fileText: '', fileError: '', reading: Boolean(file) })
  if (!file) return
  try {
    const text = await readTranscriptFile(file, parseDocument, limits?.value?.max_doc_upload_mb)
    if (form.value.file !== file) return
    form.value.fileText = text
    if (overflow.value) input.value = ''
  } catch (cause) {
    if (form.value.file === file) {
      input.value = ''
      form.value.fileError = cause instanceof ApiError && cause.code === 42200 ? cause.message : errorText(cause)
    }
  } finally {
    if (form.value.file === file) form.value.reading = false
  }
}
</script>

<template>
  <div ref="root" class="transcript-input">
    <div class="section-head"><span class="meeting-field-title">会议原文 <b class="required">*</b></span>
      <div class="switcher" aria-label="原文来源">
        <button type="button" :aria-pressed="form.mode === 'text'" @click="switchMode('text')">粘贴文本</button>
        <button type="button" :aria-pressed="form.mode === 'file'" @click="switchMode('file')">上传文档</button>
        <button v-if="$slots.audio" type="button" :aria-pressed="form.mode === 'audio'" @click="switchMode('audio')">上传录音</button>
      </div>
    </div>
    <div v-show="form.mode === 'file'" class="file-field">
      <label>选择 UTF-8 文本或 Word 文档<input ref="fileInput" type="file" accept=".txt,.docx" :aria-invalid="form.mode === 'file' && !!fieldError" @change="selectFile" /></label>
    </div>
    <div v-if="$slots.audio" v-show="form.mode === 'audio'" @input="emit('clear')" @change="emit('clear')"><slot name="audio" /></div>
    <template v-if="form.mode === 'text' || (form.mode === 'file' && form.file && !form.reading && !form.fileError)">
      <textarea v-model="text" :class="{ 'parsed-text': form.mode === 'file' }" aria-label="会议原文" :aria-invalid="!!fieldError" rows="7" placeholder="在此粘贴或编辑会议原文…" @input="emit('clear')"></textarea>
      <div class="counter">{{ count.toLocaleString() }} / {{ limits?.t1_max_chars.toLocaleString() ?? '上限待同步' }} 字</div>
    </template>
    <p v-if="form.mode === 'file' && form.reading" class="meta" role="status">正在读取文档…</p>
    <p v-if="fieldError" class="field-error" role="alert">{{ fieldError }}</p>
  </div>
</template>
