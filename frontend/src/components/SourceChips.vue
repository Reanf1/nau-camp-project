<script setup lang="ts">
import { sourceKey } from '../utils/minutesDraft'
import type { Ref } from '../types/stage1'
defineProps<{ sources: Ref[]; editing: boolean; canBind: boolean; activeIndex?: number }>()
defineEmits<{ show: [index: number]; preview: [index: number]; unpreview: [index: number]; bind: []; remove: [index: number] }>()
</script>

<template>
  <div v-if="sources.length || editing" class="source-chips">
    <span v-for="(source, i) in sources" :key="sourceKey(source)" class="citation">
      <button class="source-chip" :title="source.quote" :aria-label="'查看出处，第 ' + (source.segment_index + 1) + ' 段：' + source.quote" :aria-pressed="activeIndex === i"
        @mouseenter="$emit('preview', i)" @focus="$emit('preview', i)" @mouseleave="$emit('unpreview', i)" @blur="$emit('unpreview', i)"
        @click="$emit('show', i)">查看出处 · 第 {{ source.segment_index + 1 }} 段</button>
      <button v-if="editing" class="unlink-chip" :aria-label="'解除第 ' + (source.segment_index + 1) + ' 段出处绑定'" title="解除绑定" @click="$emit('remove', i)">×</button>
    </span>
    <button v-if="editing" class="bind-chip" :disabled="!canBind" @click="$emit('bind')">绑定出处</button>
  </div>
</template>
