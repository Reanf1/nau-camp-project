<script setup lang="ts">
import type { Ref } from '../types/stage1'
defineProps<{ sources: Ref[]; editing: boolean; canBind: boolean; activeIndex?: number }>()
defineEmits<{ show: [index: number]; bind: []; remove: [index: number] }>()
</script>

<template>
  <div v-if="sources.length || editing" class="source-chips">
    <span v-for="(source, i) in sources" :key="i" class="citation">
      <button class="source-chip" :title="source.quote" :aria-pressed="activeIndex === i" @click="$emit('show', i)">查看出处 · 第 {{ source.segment_index + 1 }} 句</button>
      <button v-if="editing" class="unlink-chip" :aria-label="'解除第 ' + (source.segment_index + 1) + ' 句出处绑定'" title="解除绑定" @click="$emit('remove', i)">×</button>
    </span>
    <button v-if="editing" class="bind-chip" :disabled="!canBind" @click="$emit('bind')">绑定出处</button>
  </div>
</template>
