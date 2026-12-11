<script setup lang="ts">
import { computed, ref, useId } from 'vue'
import { createProject, editProject } from '../api/stage2'
import { projectNameErrorText } from '../api/client'
import type { ProjectOut } from '../types/stage2'
import { projectNameKey } from '../utils/project'
import AppDialog from './AppDialog.vue'
const props = defineProps<{ project?: ProjectOut; projects: ProjectOut[] }>()
const emit = defineEmits<{ close: []; saved: [value: ProjectOut] }>()
const name = ref(props.project?.name ?? ''), description = ref(props.project?.description ?? ''), error = ref(''), busy = ref(false)
const nameInput = ref<HTMLInputElement>(), nameErrorId = useId(), attempted = ref(false)
const nameError = computed(() => {
  const key = projectNameKey(name.value)
  if (!key) return attempted.value ? '请填写项目名称。' : ''
  return props.projects.some(p => p.id !== props.project?.id && projectNameKey(p.name) === key)
    ? '已有同名项目，请修改名称或直接使用已有项目。' : ''
})
const dirty = computed(() => name.value.trim() !== (props.project?.name ?? '') || description.value.trim() !== (props.project?.description ?? ''))
async function save() {
  if (busy.value) return false
  attempted.value = true; error.value = ''
  if (nameError.value) { nameInput.value?.focus(); return false }
  busy.value = true
  try {
    const body = { name: name.value.trim(), description: description.value.trim() }
    if (props.project) {
      const changes = Object.fromEntries(Object.entries(body).filter(([k, v]) => props.project![k as keyof typeof body] !== v))
      emit('saved', Object.keys(changes).length ? await editProject(props.project.id, changes) : props.project)
    } else emit('saved', await createProject(body))
    return true
  } catch (cause) { error.value = projectNameErrorText(cause); return false }
  finally { busy.value = false }
}
defineExpose({ dirty, busy, save })
</script>
<template>
  <AppDialog compact :close-disabled="busy" :title="project ? '编辑项目' : '新建项目'" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><label>项目名称<input ref="nameInput" v-model="name" required maxlength="255"
        :aria-invalid="!!nameError || undefined" :aria-describedby="nameError ? nameErrorId : undefined" @input="error = ''" /></label>
      <p v-if="nameError" :id="nameErrorId" class="field-error" role="alert">{{ nameError }}</p>
      <label>项目说明 <small>选填</small><textarea v-model="description" rows="3" /></label></fieldset>
    <p v-if="error && !nameError" class="notice error" role="alert">{{ error }}</p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !name.trim() || !!nameError" @click="save">{{ project ? '保存修改' : '确认创建' }}</button></template>
  </AppDialog>
</template>
