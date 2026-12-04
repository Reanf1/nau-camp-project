<script setup lang="ts">
import { computed, ref } from 'vue'
import { createConclusion, createTask, editConclusion, editTask, getConclusions, getTasks } from '../api/stage2'
import { ApiError, errorText } from '../api/client'
import type { ConclusionOut, TaskOut } from '../types/stage2'
import { itemFields, itemPatch, snapshotDiff, type ItemKind } from '../utils/projectFields'
import AppDialog from './AppDialog.vue'
import ProjectItemFields from './ProjectItemFields.vue'
const props = defineProps<{ projectId: number; kind: ItemKind; item?: TaskOut | ConclusionOut }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const current = ref(props.item), base = computed(() => itemFields(current.value)), fields = ref({ ...base.value })
const busy = ref(false), error = ref(''), conflict = ref(false), remoteChanges = ref<ReturnType<typeof snapshotDiff>>([])
const label = props.kind === 'task' ? '任务' : '结论'
const dirty = computed(() => Object.keys(itemPatch(props.kind, fields.value, base.value)).length > 0)
const patch = computed(() => itemPatch(props.kind, fields.value, current.value ? base.value : undefined))
const valid = computed(() => !!(props.kind === 'task' ? fields.value.title : fields.value.content).trim() && dirty.value && !conflict.value)
async function reloadItem() {
  if (busy.value || !current.value) return
  busy.value = true; error.value = ''
  try {
    const rows = await (props.kind === 'task' ? getTasks(props.projectId) : getConclusions(props.projectId))
    const latest = rows.find(row => row.id === current.value?.id)
    if (!latest) { error.value = '该条目已删除，当前填写的内容仍保留。'; return }
    // 他人更新的字段采用最新值，用户实际改过的字段留在表单里供再次核对。
    const edits = Object.fromEntries(Object.entries(fields.value).filter(([key, value]) => value !== base.value[key as keyof typeof fields.value]))
    remoteChanges.value = snapshotDiff({ ...current.value }, { ...latest })
    current.value = latest
    fields.value = { ...base.value, ...edits }
    conflict.value = false
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
async function save() {
  if (busy.value || !valid.value) return false
  busy.value = true; error.value = ''
  try {
    const item = current.value
    if (props.kind === 'task') {
      if (item) await editTask(props.projectId, item.id, { ...patch.value, expected_revision: item.revision_no })
      else await createTask(props.projectId, patch.value)
    } else if (item) await editConclusion(props.projectId, item.id, { ...patch.value, expected_revision: item.revision_no })
    else await createConclusion(props.projectId, patch.value)
    emit('saved')
    return true
  } catch (cause) {
    conflict.value = cause instanceof ApiError && cause.code === 40901
    error.value = conflict.value ? '其他人已修改这条' + label + '。你的编辑已保留，请读取最新内容后核对。' : errorText(cause)
    return false
  } finally { busy.value = false }
}
defineExpose({ dirty, busy, save })
</script>
<template>
  <AppDialog :close-disabled="busy" :title="(item ? '编辑' : '新增') + label" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><ProjectItemFields v-model="fields" :kind="kind" /></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }} <button v-if="conflict" :disabled="busy" @click="reloadItem">重新读取最新内容</button></p>
    <div v-else-if="remoteChanges.length" class="notice amber" role="status">已读取最新内容，请核对表单后保存。
      <p v-for="field in remoteChanges" :key="field.key">{{ field.label }}：{{ field.before }} → {{ field.after }}</p></div>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button><button class="primary" :disabled="busy || !valid" @click="save">保存{{ label }}</button></template>
  </AppDialog>
</template>
