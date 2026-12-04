<script setup lang="ts">
import { computed, ref } from 'vue'
import { createProject, editProject } from '../api/stage2'
import { errorText } from '../api/client'
import type { ProjectOut } from '../types/stage2'
import AppDialog from './AppDialog.vue'
const props = defineProps<{ project?: ProjectOut; projects: ProjectOut[] }>()
const emit = defineEmits<{ close: []; saved: [value: ProjectOut] }>()
const name = ref(props.project?.name ?? ''), description = ref(props.project?.description ?? ''), error = ref(''), busy = ref(false)
const duplicate = computed(() => props.projects.some(p => p.name === name.value.trim() && p.id !== props.project?.id))
const dirty = computed(() => name.value.trim() !== (props.project?.name ?? '') || description.value.trim() !== (props.project?.description ?? ''))
async function save() {
  if (!name.value.trim() || busy.value) return false
  busy.value = true; error.value = ''
  try {
    const body = { name: name.value.trim(), description: description.value.trim() }
    if (props.project) {
      const changes = Object.fromEntries(Object.entries(body).filter(([k, v]) => props.project![k as keyof typeof body] !== v))
      emit('saved', Object.keys(changes).length ? await editProject(props.project.id, changes) : props.project)
    } else emit('saved', await createProject(body))
    return true
  } catch (cause) { error.value = errorText(cause); return false }
  finally { busy.value = false }
}
defineExpose({ dirty, busy, save })
</script>
<template>
  <AppDialog compact :close-disabled="busy" :title="project ? '编辑项目' : '新建项目'" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><label>项目名称<input v-model="name" required maxlength="255" /></label>
      <p v-if="duplicate" class="notice amber">已有同名项目，请核对是否为不同项目。</p>
      <label>项目说明 <small>选填</small><textarea v-model="description" rows="3" /></label></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !name.trim()" @click="save">{{ project ? '保存修改' : '确认创建' }}</button></template>
  </AppDialog>
</template>
