<script setup lang="ts">
import type { Ref } from '../types/stage1'
defineProps<{ sources: Ref[]; canBind: boolean }>()
defineEmits<{ show: [source: Ref]; bind: []; remove: [index: number] }>()
</script>

<template>
  <div class="source-chips">
    <span v-for="(source, i) in sources" :key="i" class="citation">
      <button class="source-chip" :title="source.quote" @click="$emit('show', source)">查看出处 · 第 {{ source.segment_index + 1 }} 句</button>
      <button class="unlink-chip" :aria-label="'解除第 ' + (source.segment_index + 1) + ' 句出处绑定'" title="解除绑定" @click="$emit('remove', i)">×</button>
    </span>
    <button class="bind-chip" :disabled="!canBind" @click="$emit('bind')">绑定出处</button>
  </div>
</template>
