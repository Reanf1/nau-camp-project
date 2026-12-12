<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { getLatestDocument, getMinutesOrNull } from '../api/stage1'
import type { Document, Minutes } from '../types/stage1'
import ActionItemMeta from './ActionItemMeta.vue'

const props = defineProps<{ meetingId: number; conflict: boolean }>()
const emit = defineEmits<{ loaded: [document: Document, minutes: Minutes | null] }>()
const readState = ref<'idle' | 'reading' | 'failed'>('idle')
const latest = shallowRef<Document>(), copy = shallowRef<Minutes | null>(null)
const notice = ref<HTMLElement>()
// 长录音的校对区可能已滚动，确保新出现的核对入口可见。
watch(notice, element => element?.scrollIntoView({ block: 'nearest' }), { flush: 'post' })

async function read() {
  if (readState.value === 'reading') return
  readState.value = 'reading'
  try {
    // 两份内容都读到后再更新提交依据，读取失败时原表单保持不变。
    const [doc, minutes] = await Promise.all([getLatestDocument(props.meetingId), getMinutesOrNull(props.meetingId)])
    latest.value = doc
    copy.value = minutes
    readState.value = 'idle'
    emit('loaded', doc, minutes)
  } catch {
    readState.value = 'failed'
  }
}
</script>

<template>
  <p v-if="conflict" ref="notice" class="notice error" role="alert">
    {{ readState === 'failed' ? '暂时无法读取最新内容，已保留你的输入。请重试。' : '原文或纪要已在其他地方更新。已保留你的输入，请读取最新内容后核对。' }}
    <button type="button" :disabled="readState === 'reading'" @click="read">{{ readState === 'reading' ? '正在读取…' : '读取最新原文和纪要' }}</button>
  </p>
  <section v-else-if="latest" ref="notice" class="notice amber">
    <p role="status">已读取最新内容，请与当前输入核对后再确认。</p>
    <details open><summary>最新原文（第 {{ latest.version }} 版）</summary>
      <p class="read-content" tabindex="0">{{ latest.raw_text }}</p>
    </details>
    <details v-if="copy" open><summary>最新纪要</summary>
      <div class="read-content" tabindex="0">
        <p>{{ copy.summary }}</p>
        <p v-for="item in copy.conclusions" :key="item.id">结论 · {{ item.content }}</p>
        <div v-for="item in copy.action_items" :key="item.id">行动项 · {{ item.content }}<ActionItemMeta :item="item" /></div>
        <p v-for="item in copy.pending_items" :key="item.id">待确认 · {{ item.content }}</p>
      </div>
    </details>
    <p v-else>尚无已保存的纪要。</p>
  </section>
</template>

<style scoped>
.read-content { max-height: 12rem; overflow: auto; }
</style>
