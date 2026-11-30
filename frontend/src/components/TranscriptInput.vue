<script setup lang="ts">
import { computed, inject } from 'vue'
import { activeText, limitsKey, type TranscriptForm } from '../utils/transcript'
import { codepoints } from '../utils/codepoint'

const form = defineModel<TranscriptForm>({ required: true })
const limits = inject(limitsKey)
const count = computed(() => codepoints(activeText(form.value)).length)
async function selectFile(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0] ?? null
  Object.assign(form.value, { file, fileText: '', fileError: '', reading: Boolean(file) })
  if (!file) return
  try {
    if (!/\.txt$/i.test(file.name)) throw new Error('请选择 .txt 文件')
    const maxMb = limits?.value?.max_doc_upload_mb
    if (maxMb && file.size > maxMb * 1024 * 1024) throw new Error('文件超过上传上限 ' + maxMb + ' MB')
    const text = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer())
    if (form.value.file === file) form.value.fileText = text
  } catch (cause) {
    if (form.value.file === file) form.value.fileError = cause instanceof TypeError ? '请使用 UTF-8 编码的 .txt 文件' : (cause as Error).message
  } finally {
    if (form.value.file === file) form.value.reading = false
  }
}
</script>

<template>
  <div class="transcript-input">
    <div class="section-head"><strong>会议原文 <small>必填</small></strong>
      <div class="switcher" aria-label="原文来源">
        <button type="button" :aria-pressed="form.mode === 'text'" @click="form.mode = 'text'">粘贴文本</button>
        <button type="button" :aria-pressed="form.mode === 'file'" @click="form.mode = 'file'">上传 .txt</button>
      </div>
    </div>
    <textarea v-show="form.mode === 'text'" v-model="form.text" aria-label="会议原文" rows="7" placeholder="在此粘贴会议逐字稿…"></textarea>
    <div v-show="form.mode === 'file'" class="file-field">
      <label>选择 UTF-8 文本文件<input type="file" accept=".txt,text/plain" @change="selectFile" /></label>
      <p v-if="form.fileError" class="field-error" role="alert">{{ form.fileError }}</p>
    </div>
    <div class="counter" :class="{ 'field-error': limits && count > limits.t1_max_chars }">
      {{ form.reading && form.mode === 'file' ? '读取中…' : count.toLocaleString() }} / {{ limits?.t1_max_chars.toLocaleString() ?? '上限待同步' }} 字
    </div>
  </div>
</template>
