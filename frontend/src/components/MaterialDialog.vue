<script setup lang="ts">
import { computed, inject, onMounted, ref } from 'vue'
import { getMinutes, listMeetings } from '../api/stage1'
import { ApiError } from '../api/client'
import { createMaterial, editMaterial, getRevision, listMaterials, uploadMaterial } from '../api/stage3'
import type { Meeting } from '../types/stage1'
import type { MaterialOut, RevisionOut } from '../types/stage3'
import { capabilitiesKey, kindLabels, topicError, validateDocument } from '../utils/topic'
import { useDraftGuard } from '../utils/draftGuard'
import { meetingTime } from '../utils/meetingForm'
import { ask } from '../utils/decisions'
import AppDialog from './AppDialog.vue'
import AppSelect from './AppSelect.vue'

type Mode = 'paste' | 'upload' | 'minutes'
const props = defineProps<{ topicId: number; materials: MaterialOut[]; material?: MaterialOut; reupload?: boolean }>()
const emit = defineEmits<{ close: []; saved: [material: MaterialOut]; reloaded: [material: MaterialOut] }>()
const caps = inject(capabilitiesKey),
  original = props.material
const baseline = ref(original)
const fileInput = ref<HTMLInputElement>()
const conflict = ref(false)
const comparison = ref<RevisionOut>()
const mode = ref<Mode>(props.reupload ? 'upload' : 'paste'),
  kind = ref<MaterialOut['kind']>(original?.kind ?? 'document')
const title = ref(original?.title ?? ''),
  text = ref(''),
  baseText = ref(''),
  file = ref<File>(),
  mid = ref<number>()
const meetings = ref<Meeting[]>([]),
  loadedMeetings = ref(false),
  loading = ref(false),
  loadError = ref(false),
  busy = ref(false),
  error = ref('')
const limit = computed(() => Math.min(10, caps?.value?.limits.max_doc_upload_mb ?? 10))
const modes = [
  { value: 'paste', label: '在线粘贴文本' },
  { value: 'upload', label: '上传文档' },
  { value: 'minutes', label: '导入已有会议纪要' }
] as const
const kindOptions = computed(() =>
  (Object.keys(kindLabels) as MaterialOut['kind'][]).map((value) => ({
    value,
    label: kindLabels[value],
    disabled: value === 'minutes_snapshot' && mode.value !== 'minutes' && !original?.source_minutes_id
  }))
)
const dirty = computed(
  () =>
    title.value !== (baseline.value?.title ?? '') ||
    (mode.value !== 'minutes' && kind.value !== (baseline.value?.kind ?? 'document')) ||
    text.value !== baseText.value ||
    !!file.value ||
    !!mid.value
)
const mayClose = useDraftGuard(dirty, busy, save)
async function close() {
  if (!busy.value && (await mayClose())) emit('close')
}
async function read() {
  if (loading.value) return
  loading.value = true
  loadError.value = false
  error.value = ''
  try {
    if (baseline.value && conflict.value) {
      const previous = baseline.value
      const latest = (await listMaterials(props.topicId)).find(m => m.id === previous.id)
      if (!latest) throw new Error('这份材料已归档，无法继续保存。本地填写的内容仍可复制。')
      const revision = await getRevision(latest.id, latest.current_version)
      // 沿用他人更新过的未改字段；本地已编辑的字段和已选文件留给用户核对。
      if (title.value === previous.title) title.value = latest.title
      if (kind.value === previous.kind) kind.value = latest.kind
      if (text.value === baseText.value) text.value = revision.normalized_text
      baseText.value = revision.normalized_text
      baseline.value = latest
      comparison.value = revision
      conflict.value = false
      emit('reloaded', latest)
    } else if (original && !props.reupload) {
      const rev = await getRevision(original.id, original.current_version)
      baseText.value = text.value = rev.normalized_text
    } else if (mode.value === 'minutes' && !loadedMeetings.value) {
      meetings.value = (await listMeetings()).filter((m) => m.has_minutes)
      loadedMeetings.value = true
    }
  } catch (e) {
    error.value = topicError(e)
    loadError.value = true
  } finally {
    loading.value = false
  }
}
onMounted(read)
async function switchMode(next: Mode) {
  if (text.value || file.value || mid.value) {
    if (
      (await ask({
        title: '切换材料录入方式？',
        message: '切换后将清除当前正文、文件或来源会议，保留填写的标题。',
        accept: '切换方式',
        cancel: '继续编辑'
      })) !== 'accept'
    )
      return
    text.value = ''
    file.value = undefined
    mid.value = undefined
  }
  mode.value = next
  error.value = ''
  loadError.value = false
  if (next === 'minutes') await read()
}
function pick(event: Event) {
  const input = event.target as HTMLInputElement
  file.value = undefined
  error.value = ''
  const f = input.files?.[0]
  if (!f) return
  try {
    validateDocument(f, limit.value)
    file.value = f
  } catch (e) {
    input.value = ''
    error.value = topicError(e)
  }
}
async function save() {
  if (loading.value || busy.value || loadError.value || conflict.value) return false
  busy.value = true
  error.value = ''
  try {
    let result: MaterialOut
    if (mode.value === 'upload') {
      if (!file.value) throw new Error('请先选择要上传的文档。')
      result = await uploadMaterial(props.topicId, file.value, title.value, kind.value, baseline.value)
    } else if (mode.value === 'minutes') {
      if (!mid.value) throw new Error('请先选择一场已有纪要的会议。')
      const minutes = await getMinutes(mid.value)
      if (minutes.status !== 'saved') throw new Error('该会议的纪要尚未保存，请稍后重试。')
      if (props.materials.some(m => m.source_minutes_id === minutes.id))
        throw new Error('该会议纪要已在本主题材料中，请直接在列表中编辑或同步。')
      result = await createMaterial(props.topicId, {
        source_format: 'minutes',
        source_minutes_id: minutes.id,
        kind: 'minutes_snapshot',
        title: title.value.trim() || undefined
      })
    } else {
      if (!title.value.trim() || !text.value.trim()) throw new Error('请填写材料标题和正文。')
      if (baseline.value) {
        if (!dirty.value) {
          emit('close')
          return true
        }
        result = await editMaterial(baseline.value.id, {
          expected_version: baseline.value.current_version,
          title: title.value.trim(),
          kind: kind.value,
          text: text.value !== baseText.value ? text.value : undefined
        })
      } else
        result = await createMaterial(props.topicId, {
          title: title.value.trim(),
          kind: kind.value,
          text: text.value,
          source_format: 'paste'
        })
    }
    emit('saved', result)
    return true
  } catch (e) {
    conflict.value = e instanceof ApiError && e.code === 40901
    if (!conflict.value) error.value = topicError(e)
    return false
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <AppDialog
    :title="reupload ? '重新上传材料' : material ? '编辑材料' : '新增材料'"
    :close-disabled="busy"
    @cancel="close"
  >
    <fieldset :disabled="busy || loading">
      <label v-if="!material"
        >录入方式<AppSelect :model-value="mode" label="录入方式" :options="modes" @update:model-value="switchMode"
      /></label>
      <label
        >材料类型<AppSelect
          :model-value="mode === 'minutes' ? 'minutes_snapshot' : kind"
          :disabled="mode === 'minutes'"
          label="材料类型"
          :options="kindOptions"
          @update:model-value="kind = $event"
      /></label>
      <label
        >材料标题<input
          v-model="title"
          maxlength="255"
          :placeholder="
            mode === 'minutes'
              ? '可留空，使用会议标题'
              : mode === 'upload'
                ? '可留空，沿用原标题或文件名'
                : '填写材料标题'
          "
      /></label>
      <label v-if="mode === 'minutes'"
        >选择会议<AppSelect
          v-model="mid"
          label="选择会议"
          :options="meetings.map((m) => ({ value: m.id, label: meetingTime(m) + ' · ' + m.title }))"
          placeholder="请选择已有纪要的会议"
        />
        <small v-if="loadedMeetings && !meetings.length">暂无已保存纪要的会议。</small></label
      >
      <div v-else-if="mode === 'upload'" class="material-upload">
        <input ref="fileInput" hidden type="file" accept=".txt,.md,.docx,.xlsx,.pdf" @change="pick" />
        <button type="button" :disabled="busy || loading" @click="fileInput?.click()">
          {{ file ? '重新选择文档' : '选择文档' }}
        </button>
        <small v-if="file">已选文档 · {{ file.name }}</small>
        <small>支持 TXT、Markdown、Word、Excel 和文字型 PDF，每份最多 {{ limit }} MiB。</small>
      </div>
      <label v-else
        >材料正文<textarea v-model="text" rows="8" :disabled="loadError" placeholder="粘贴或编辑材料原文" />
      </label>
    </fieldset>
    <details v-if="comparison && !conflict" open>
      <summary>核对最新材料（第 {{ comparison.version }} 版）</summary>
      <p>{{ comparison.title }} · {{ kindLabels[comparison.kind] }}</p>
      <p class="read-content topic-scroll">{{ comparison.normalized_text }}</p>
    </details>
    <p v-if="loading" class="meta">正在读取…</p>
    <template #feedback
      ><p v-if="error || conflict" class="notice error dialog-feedback" role="alert">
        {{ error || '这份材料刚被其他人更新，请先读取最新版本核对后再保存。' }}
        <button v-if="conflict || loadError" :disabled="loading" @click="read">{{ conflict ? '读取最新版本' : '重新读取' }}</button>
      </p></template
    >
    <template #actions
      ><button :disabled="busy" @click="close">取消</button
      ><button class="primary" :disabled="busy || loading || loadError || conflict" @click="save">
        {{ busy ? '正在保存…' : '保存材料' }}
      </button></template
    >
  </AppDialog>
</template>
<style scoped>
.material-upload { margin-top: .75rem; }
.material-upload small { display: block; margin-top: .35rem; overflow-wrap: anywhere; }
</style>
