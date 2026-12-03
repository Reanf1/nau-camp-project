<script setup lang="ts">
import { computed, ref } from 'vue'
import { createProject, editProject } from '../api/stage2'
import { errorText } from '../api/client'
import type { NewProject, ProjectOut } from '../types/stage2'
import AppDialog from './AppDialog.vue'
const props = defineProps<{ project?: ProjectOut; group?: NewProject; projects: ProjectOut[] }>()
const emit = defineEmits<{ close: []; saved: [value: ProjectOut]; prepared: [value: NewProject] }>()
const name = ref(props.project?.name ?? props.group?.name ?? ''), description = ref(props.project?.description ?? props.group?.description ?? ''), error = ref(''), busy = ref(false)
const duplicate = computed(() => props.projects.some(p => p.name === name.value.trim() && p.id !== props.project?.id))
async function save() {
  if (!name.value.trim() || busy.value) return
  busy.value = true; error.value = ''
  try {
    const body = { name: name.value.trim(), description: description.value.trim() }
    if (props.group) emit('prepared', { ...body, draft_key: props.group.draft_key })
    else if (props.project) {
      const changes = Object.fromEntries(Object.entries(body).filter(([k, v]) => props.project![k as keyof typeof body] !== v))
      emit('saved', Object.keys(changes).length ? await editProject(props.project.id, changes) : props.project)
    } else emit('saved', await createProject(body))
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <AppDialog compact :title="group ? '创建并归入' : project ? '编辑项目' : '新建项目'" @cancel="!busy && emit('close')">
    <p v-if="group" class="meta">确认归属时将创建此项目，同组事项会归入同一项目。</p>
    <fieldset :disabled="busy"><label>项目名称<input v-model="name" required maxlength="255" /></label>
      <p v-if="duplicate" class="notice amber">已有同名项目，请核对是否为不同项目。</p>
      <label>项目说明 <small>选填</small><textarea v-model="description" rows="3" /></label></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" :disabled="busy || !name.trim()" @click="save">{{ group ? '用于同组事项' : project ? '保存修改' : '确认创建' }}</button></template>
  </AppDialog>
</template>
