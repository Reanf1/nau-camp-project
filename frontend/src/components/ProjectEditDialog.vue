<script setup lang="ts">
import { computed, ref } from 'vue'
import { createProject, editProject } from '../api/stage2'
import { errorText } from '../api/client'
import type { ProjectOut } from '../types/stage2'
import AppDialog from './AppDialog.vue'
const props = defineProps<{ project?: ProjectOut; initialName?: string; projects: ProjectOut[] }>()
const emit = defineEmits<{ close: []; saved: [value: ProjectOut] }>()
const name = ref(props.project?.name ?? props.initialName ?? ''), description = ref(props.project?.description ?? ''), error = ref(''), busy = ref(false)
const duplicate = computed(() => props.projects.some(p => p.name === name.value.trim() && p.id !== props.project?.id))
async function save() {
  if (!name.value.trim() || busy.value) return
  busy.value = true; error.value = ''
  try {
    const body = { name: name.value.trim(), description: description.value.trim() }
    if (props.project) {
      const changes = Object.fromEntries(Object.entries(body).filter(([k, v]) => props.project![k as keyof typeof body] !== v))
      emit('saved', Object.keys(changes).length ? await editProject(props.project.id, changes) : props.project)
    } else emit('saved', await createProject(body))
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <AppDialog compact :title="project ? '编辑项目' : '新建项目'" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><label>项目名称<input v-model="name" required maxlength="255" /></label>
      <p v-if="duplicate" class="notice amber">已有同名项目，请核对是否为不同项目。</p>
      <label>项目说明 <small>选填</small><textarea v-model="description" rows="3" /></label></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !name.trim()" @click="save">{{ project ? '保存修改' : '确认创建' }}</button></template>
  </AppDialog>
</template>
