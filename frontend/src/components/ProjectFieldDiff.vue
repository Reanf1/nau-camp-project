<script setup lang="ts">
import { computed } from 'vue'
import type { EventSnapshot } from '../types/stage2'
import { snapshotDiff } from '../utils/projectFields'

const props = defineProps<{ before: EventSnapshot | null; after: EventSnapshot | null }>()
const changes = computed(() => snapshotDiff(props.before, props.after))
</script>
<template>
  <dl v-if="changes.length" class="diff-list">
    <div v-for="field in changes" :key="field.key"><dt>{{ field.label }}</dt>
      <dd><template v-if="before"><span class="meta">{{ field.before }}</span> → </template>{{ field.after }}</dd></div>
  </dl>
</template>
