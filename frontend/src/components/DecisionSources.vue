<script setup lang="ts">
import type { DecisionRef, Snapshot } from '../types/stage3'
import { lockedSource } from '../utils/topic'
defineProps<{ refs: DecisionRef[]; snapshot: Snapshot[] }>()
defineEmits<{ view: [s: Snapshot, r: DecisionRef] }>()
</script>
<template>
  <div class="source-chips">
    <template v-for="(r, i) in refs" :key="i"
      ><template v-for="s in [lockedSource(snapshot, r)]" :key="s?.material_revision_id">
        <button v-if="s" class="evidence-link" :title="'查看出处 · ' + s.title + '（第 ' + s.version + ' 版）'" @click="$emit('view', s, r)">
          查看出处 · <span class="evidence-title">{{ s.title }}</span><span>（第 {{ s.version }} 版）</span>
        </button>
      </template></template
    >
  </div>
</template>
