<script setup lang="ts">
import { computed, ref } from 'vue'
import { createConclusion, createTask, editConclusion, editTask } from '../api/stage2'
import { errorText } from '../api/client'
import type { ConclusionOut, TaskOut } from '../types/stage2'
import { itemFields, itemPatch, type ItemKind } from '../utils/projectFields'
import AppDialog from './AppDialog.vue'
import ProjectItemFields from './ProjectItemFields.vue'
const props = defineProps<{ projectId: number; kind: ItemKind; item?: TaskOut | ConclusionOut }>()
const emit = defineEmits<{ close: []; saved: [] }>()
const base = itemFields(props.item), fields = ref({ ...base }), busy = ref(false), error = ref('')
const label = props.kind === 'task' ? '任务' : '结论'
const patch = computed(() => itemPatch(props.kind, fields.value, props.item ? base : undefined))
const valid = computed(() => !!(props.kind === 'task' ? fields.value.title : fields.value.content).trim() && Object.keys(patch.value).length > 0)
async function save() {
  if (!valid.value || busy.value) return
  busy.value = true; error.value = ''
  try {
    if (props.kind === 'task') {
      if (props.item) await editTask(props.projectId, props.item.id, patch.value)
      else await createTask(props.projectId, patch.value)
    } else if (props.item) await editConclusion(props.projectId, props.item.id, patch.value)
    else await createConclusion(props.projectId, patch.value)
    emit('saved')
  } catch (cause) { error.value = errorText(cause) }
  finally { busy.value = false }
}
</script>
<template>
  <AppDialog :title="(item ? '编辑' : '新增') + label" @cancel="!busy && emit('close')">
    <fieldset :disabled="busy"><ProjectItemFields v-model="fields" :kind="kind" /></fieldset>
    <p v-if="error" class="notice error" role="alert">{{ error }}</p>
    <template #actions><button :disabled="busy" @click="emit('close')">取消</button><button class="primary" :disabled="busy || !valid" @click="save">保存{{ label }}</button></template>
  </AppDialog>
</template>
