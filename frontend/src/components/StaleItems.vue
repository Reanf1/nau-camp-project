<script setup lang="ts">
import { ref, watch } from 'vue'
import { ApiError, errorText } from '../api/client'
import { resolveStaleItem } from '../api/stage2'
import type { ProjectDetail, StaleProjectItem, StaleResolution } from '../types/stage2'

const props = defineProps<{ items: StaleProjectItem[]; disabled?: boolean }>()
const emit = defineEmits<{ refresh: [project?: ProjectDetail] }>()
const busy = ref(false), error = ref(''), conflict = ref(false)
watch(() => props.items, () => { conflict.value = false; error.value = '' })
function refresh() {
  error.value = ''
  emit('refresh')
}
async function resolve(item: StaleProjectItem, decision: StaleResolution['decision']) {
  if (busy.value || props.disabled || conflict.value) return
  busy.value = true; error.value = ''
  try {
    // 同一条目可能有多条来源，不能只用第一条记录判断用户核对过的范围。
    const project = await resolveStaleItem(item.project_id, { entity_type: item.entity_type, entity_id: item.entity_id,
      source_meeting_id: item.source_meeting_id, expected_event_ids: item.event_ids, decision })
    emit('refresh', project)
  } catch (cause) {
    conflict.value = cause instanceof ApiError && cause.code === 40903
    error.value = conflict.value ? '条目的来源已变化，本次操作未生效。请读取最新条目后重新核对。' : errorText(cause)
  } finally { busy.value = false }
}
</script>
<template>
  <section v-if="items?.length" class="notice amber stale-items">
    <h3>待核对的过时项目条目</h3>
    <p>这些条目的来源已从当前纪要移除。撤回后，项目会按其余会议和人工修改恢复；仅由旧纪要产生的条目将被删除。</p>
    <article v-for="item in items" :key="item.id">
      <strong>{{ item.code }} · {{ item.title }}</strong>
      <span v-if="item.event_ids?.length > 1" class="tag">涉及 {{ item.event_ids.length }} 次修改</span>
      <p>「{{ item.project_name }}」中的{{ item.entity_type === 'task' ? '任务' : '结论' }}，由「{{ item.source_meeting_title }}」的旧版纪要{{ item.action_kind === 'created' ? '新建' : '推进' }}。</p>
      <div class="toolbar-actions"><button :disabled="disabled || busy || conflict" @click="resolve(item, 'keep')">保留</button>
        <button class="quiet delete" :disabled="disabled || busy || conflict" @click="resolve(item, 'withdraw')">撤回</button></div>
    </article>
    <p v-if="error" role="alert" class="field-error">{{ error }}
      <button v-if="conflict" :disabled="disabled || busy" @click="refresh">读取最新条目</button>
    </p>
  </section>
</template>
