<script setup lang="ts">
import { inject, ref } from 'vue'
import { audioDuration, validateAudio } from '../utils/audio'
import { limitsKey } from '../utils/transcript'

const emit = defineEmits<{ select: [file: File | null, duration?: number]; reading: [value: boolean] }>()
const limits = inject(limitsKey), error = ref('')
const fileInput = ref<HTMLInputElement>()
function resetFileInput() { if (fileInput.value) fileInput.value.value = '' }
defineExpose({ resetFileInput })
let sequence = 0
async function select(event: Event) {
  const input = event.target as HTMLInputElement, file = input.files?.[0], turn = ++sequence
  error.value = ''; emit('select', null)
  emit('reading', !!file && !!limits?.value)
  if (!file || !limits?.value) return
  try {
    validateAudio(file, limits.value)
    const duration = await audioDuration(file)
    if (sequence !== turn) return
    validateAudio(file, limits.value, duration)
    emit('select', file, duration)
  } catch (cause) {
    if (sequence === turn) { input.value = ''; error.value = (cause as Error).message }
  }
  finally { if (sequence === turn) emit('reading', false) }
}
</script>
<template>
  <label class="file-field">选择会议录音
    <input ref="fileInput" type="file" :disabled="!limits" :aria-invalid="!!error" :accept="limits?.audio_formats.map(x => '.' + x).join(',')" @change="select" />
    <small v-if="limits">{{ limits.audio_formats.join('、') }} · 最大 {{ limits.max_audio_upload_mb }} MiB · 最长 {{ limits.max_audio_duration_seconds % 60 ? limits.max_audio_duration_seconds + ' 秒' : limits.max_audio_duration_seconds / 60 + ' 分钟' }}。长录音推荐使用 MP3 / M4A 格式。</small>
    <small v-else>正在等待服务返回录音上传限制。</small>
  </label>
  <p v-if="error" class="field-error" role="alert">{{ error }}</p>
</template>
