<script setup lang="ts">
import AppSelect from './AppSelect.vue'
import { namedOptions } from '../utils/selectOptions'
import { requestNumber } from '../utils/requestId'
import { computed, ref } from 'vue'
import { migrateTask } from '../api/stage2'
import { ApiError, errorText } from '../api/client'
import type { ProjectOut, TaskOut } from '../types/stage2'

import AppDialog from './AppDialog.vue'
const props = defineProps<{ project: ProjectOut; projects: ProjectOut[]; task: TaskOut }>()
const emit = defineEmits<{ close: []; saved: []; refresh: [] }>()
const destination = ref<number>(), reason = ref(''), busy = ref(false), error = ref(''), stale = ref(false)
const targets = computed(() => props.projects.filter(p => p.id !== props.project.id)), requestId = requestNumber()
async function save() {
  const target = targets.value.find(p => p.id === destination.value)
  if (!target || busy.value) return
  const body = { target_project_id: target.id, expected_source_state_revision: props.project.state_revision,
    expected_target_state_revision: target.state_revision, expected_task_revision: props.task.revision_no, change_reason: reason.value.trim() }
  busy.value = true; error.value = ''; stale.value = false
  try { await migrateTask(props.task.id, { ...body, request_id: requestId(body) }); emit('saved') }
  catch (cause) { error.value = errorText(cause); stale.value = cause instanceof ApiError && cause.code === 40903 }
  finally { busy.value = false }
}
</script>
<template>
  <AppDialog title="迁移任务" @cancel="!busy && emit('close')">
    <p class="dialog-message">将「{{ task.title }}」（{{ task.task_code }}）迁入其他项目。任务在目标项目获得新编号，两边的发展过程均保留迁移记录。</p>
    <fieldset :disabled="busy"><label>迁入项目<AppSelect v-model="destination" label="迁入项目" :options="[{ value: undefined, label: '请选择项目', disabled: true }, ...namedOptions(targets)]" /></label>
      <p v-if="!targets.length" class="meta">请先创建一个可迁入的其他项目。</p>
      <label>迁移原因<textarea v-model="reason" rows="2" required /></label></fieldset>
    <p v-if="error" role="alert" class="notice error">{{ error }} <button v-if="stale" @click="emit('refresh')">读取最新版本</button></p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !destination || !reason.trim()" @click="save">确认迁移</button></template>
  </AppDialog>
</template>
