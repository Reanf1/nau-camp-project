<script setup lang="ts">
import type { AuditChangeGroup } from '../utils/auditChanges'

defineProps<{ groups: AuditChangeGroup[] }>()
</script>

<template>
  <dl class="audit-groups">
    <div v-for="(group, index) in groups" :key="index">
      <dt>{{ group.title }}</dt>
      <dd><ul><li v-for="(item, line) in group.items" :key="line">{{ item }}</li></ul></dd>
    </div>
  </dl>
</template>
