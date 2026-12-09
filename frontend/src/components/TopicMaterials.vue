<script setup lang="ts">
import { ref } from 'vue'
import { ApiError } from '../api/client'
import type { MaterialOut } from '../types/stage3'
import { archiveMaterial, editMaterial } from '../api/stage3'
import { canAddMaterial, formatLabels, kindLabels, topicError } from '../utils/topic'
import { localMinute } from '../utils/meetingForm'
import { ask } from '../utils/decisions'
import MaterialDialog from './MaterialDialog.vue'
const props = defineProps<{ topicId: number; materials: MaterialOut[]; refresh: () => Promise<void> }>()
const emit = defineEmits<{ update: [m: MaterialOut]; view: [m: MaterialOut] }>()
const form = ref<{ material?: MaterialOut; reupload?: boolean }>(),
  busy = ref(false),
  error = ref('')
const conflictId = ref<number>()
function saved(m: MaterialOut) {
  form.value = undefined
  error.value = ''
  conflictId.value = undefined
  emit('update', m)
}
async function reload() {
  busy.value = true
  try {
    await props.refresh()
    conflictId.value = undefined
    error.value = ''
  } catch (e) {
    error.value = topicError(e)
  } finally {
    busy.value = false
  }
}
async function change(m: MaterialOut, archive = false) {
  if (busy.value || (!archive && conflictId.value === m.id)) return
  if ((await ask(archive ? {
      title: '归档「' + m.title + '」？',
      message: '归档后，新分析将排除这份材料。历史分析仍可回查当时的版本。',
      accept: '确认归档',
      danger: true
    } : {
      title: '同步最新会议纪要？',
      message: '同步后将生成新版本并替换当前材料正文。如曾手动编辑过正文，旧版本仍保留在历史分析出处中。',
      accept: '确认同步'
    })) !== 'accept') return
  busy.value = true
  error.value = ''
  try {
    saved(archive ? await archiveMaterial(m.id) : await editMaterial(m.id, {
      sync_from_minutes: true, expected_version: m.current_version
    }))
  } catch (e) {
    if (e instanceof ApiError && e.code === 40901) {
      conflictId.value = m.id
      error.value = '「' + m.title + '」已被其他人更新，请读取最新版本，核对后再同步。'
    } else error.value = topicError(e)
  } finally {
    busy.value = false
  }
}
</script>
<template>
  <section class="paper editor-section">
    <div class="section-head">
      <h2>主题材料</h2>
      <button class="primary" :disabled="busy || !canAddMaterial(materials.length)" @click="form = {}">
        ＋ 新增材料
      </button>
    </div>
    <p class="meta">{{ materials.length }} / 5 份有效材料</p>
    <p v-if="materials.length < 3" class="notice amber">至少准备 3 份材料才可开始多源分析。</p>
    <p v-else-if="materials.length === 5" class="meta">已达 5 份上限，可继续更新已有材料。</p>
    <p v-if="error" class="notice error" role="alert">{{ error }}
      <button v-if="conflictId" :disabled="busy" @click="reload">读取最新版本</button>
    </p>
    <div class="topic-scroll">
      <article v-for="m in materials" :key="m.id" class="entry material-card" :class="'material-' + m.kind">
        <div class="badges">
          <span class="tag">{{ kindLabels[m.kind] }}</span
          ><span class="meta">{{ formatLabels[m.source_format] }} · 第 {{ m.current_version }} 版</span>
        </div>
        <h3>{{ m.title }}</h3>
        <p class="meta">更新于 {{ localMinute(m.updated_at) }}</p>
        <p v-if="m.source_minutes_outdated" class="notice amber">
          原会议纪要有更新 <button :disabled="busy || conflictId === m.id" @click="change(m)">同步最新纪要</button>
        </p>
        <div class="toolbar-actions">
          <button @click="emit('view', m)">查看原文</button
          ><button :disabled="busy" @click="form = { material: m }">编辑</button
          ><button v-if="m.source_minutes_id == null" :disabled="busy" @click="form = { material: m, reupload: true }">重新上传</button
          ><button class="quiet delete" :disabled="busy" @click="change(m, true)">归档</button>
        </div>
      </article>
    </div>
    <MaterialDialog v-if="form" :topic-id="topicId" :materials="materials" v-bind="form" @saved="saved" @reloaded="emit('update', $event)" @close="form = undefined" />
  </section>
</template>
