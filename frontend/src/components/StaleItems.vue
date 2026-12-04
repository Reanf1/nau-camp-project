<script setup lang="ts">
import { ref } from 'vue'
import { ApiError, errorText } from '../api/client'
import { resolveStaleItem } from '../api/stage2'
import type { ProjectDetail, StaleProjectItem, StaleResolution } from '../types/stage2'

const props = defineProps<{ items: StaleProjectItem[]; disabled?: boolean }>()
const emit = defineEmits<{ refresh: [project?: ProjectDetail] }>()
const busy = ref(false), error = ref('')
async function resolve(item: StaleProjectItem, decision: StaleResolution['decision']) {
  if (busy.value || props.disabled) return
  busy.value = true; error.value = ''
  try {
    const project = await resolveStaleItem(item.project_id, { entity_type: item.entity_type, entity_id: item.entity_id,
      source_meeting_id: item.source_meeting_id, decision })
    emit('refresh', project)
  } catch (cause) {
    error.value = errorText(cause)
    if (cause instanceof ApiError && cause.code === 40903) emit('refresh')
  } finally { busy.value = false }
}
</script>
<template>
  <section v-if="items?.length" class="notice amber stale-items">
    <h3>待核对的过时项目条目</h3>
    <p>这些条目的来源已从当前纪要移除。撤回后，项目会按其余会议和人工修改恢复；仅由旧纪要产生的条目将被删除。</p>
    <article v-for="item in items" :key="item.id">
      <strong>{{ item.code }} · {{ item.title }}</strong>
      <p>「{{ item.project_name }}」中的{{ item.entity_type === 'task' ? '任务' : '结论' }}，由「{{ item.source_meeting_title }}」的旧版纪要{{ item.action_kind === 'created' ? '新建' : '推进' }}。</p>
      <div class="toolbar-actions"><button :disabled="disabled || busy" @click="resolve(item, 'keep')">保留</button>
        <button class="quiet delete" :disabled="disabled || busy" @click="resolve(item, 'withdraw')">撤回</button></div>
    </article>
    <p v-if="error" role="alert" class="field-error">{{ error }}</p>
  </section>
</template>
