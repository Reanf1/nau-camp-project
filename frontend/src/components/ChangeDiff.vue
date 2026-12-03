<script setup lang="ts">
import { computed } from 'vue'
import type { ChangeOut } from '../types/stage2'
import { snapshotDiff } from '../utils/project'
const props = defineProps<{ kind: ChangeOut['entity_type']; before: Record<string, unknown> | null; after: Record<string, unknown> | null }>()
const changes = computed(() => snapshotDiff(props.kind, props.before, props.after))
</script>
<template>
  <dl v-if="changes.length" class="diff-list">
    <div v-for="field in changes" :key="field.key"><dt>{{ field.label }}</dt>
      <dd><template v-if="before"><span class="meta">{{ field.before }}</span> → </template>{{ field.after }}</dd></div>
  </dl>
  <p v-else class="meta">没有字段变化。</p>
</template>
