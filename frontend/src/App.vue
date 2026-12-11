<script setup lang="ts">
import { computed, onMounted, provide, ref } from 'vue'
import { getCapabilities } from './api/stage1'
import { errorText } from './api/client'
import type { Capabilities } from './types/stage1'
import { limitsKey } from './utils/transcript'
import { capabilitiesKey } from './utils/topic'
import TaskQueue from './components/TaskQueue.vue'
import CurrentTimePanel from './components/CurrentTimePanel.vue'
import AppDialog from './components/AppDialog.vue'
import { answer, decision } from './utils/decisions'

const capabilities = ref<Capabilities>()
const serviceError = ref('')
provide(limitsKey, computed(() => capabilities.value?.limits))
provide(capabilitiesKey, capabilities)
async function refresh() {
  try { capabilities.value = await getCapabilities(); serviceError.value = '' }
  catch (cause) { serviceError.value = errorText(cause) }
}
onMounted(refresh)
</script>

<template>
  <header class="masthead">
    <div class="mast-inner">
      <RouterLink to="/meetings" class="brand">
        <span class="brand-mark" aria-hidden="true"><i></i><i></i><i></i></span>
        <span>会议工作台</span>
      </RouterLink>
      <nav aria-label="模块导航">
        <RouterLink to="/meetings" :class="{ selected: $route.name === 'workbench' }">会议纪要</RouterLink>
        <RouterLink to="/projects" :class="{ selected: $route.name === 'project-detail' }">项目跟进</RouterLink>
        <RouterLink to="/topics" :class="{ selected: $route.name === 'topic-detail' }">决策分析</RouterLink>
      </nav>
      <div class="system-status">
        <button class="system-badge" :class="{ online: capabilities?.llm.available && !serviceError }"
          :title="serviceError || capabilities?.llm.model || '刷新能力状态'" @click="refresh">
          <i></i>{{ serviceError ? '能力未连接' : capabilities ? (capabilities.llm.available ? (capabilities.llm.mode === 'mock' ? '模拟模型' : '模型可用') : '模型未就绪') : '连接中' }}
        </button>
        <TaskQueue /><CurrentTimePanel />
      </div>
    </div>
  </header>
  <main class="workspace">
    <RouterView v-slot="{ Component, route }"><component :is="Component" :key="route.path" /></RouterView>
  </main>
  <AppDialog v-if="decision" :title="decision.title" compact @cancel="answer('cancel')">
    <p class="dialog-message">{{ decision.message }}</p>
    <template #actions>
      <button v-if="!decision.noticeOnly" @click="answer('cancel')">{{ decision.cancel || '取消' }}</button>
      <button v-if="decision.discard" @click="answer('discard')">{{ decision.discard }}</button>
      <button :class="decision.danger ? 'danger' : 'primary'" @click="answer('accept')">{{ decision.accept }}</button>
    </template>
  </AppDialog>
</template>
