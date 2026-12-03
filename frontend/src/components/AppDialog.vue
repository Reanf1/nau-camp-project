<script setup lang="ts">
import { onMounted, ref, useId } from 'vue'
import { isBackdropPointer } from '../utils/dialogPointer'

const props = defineProps<{ closeDisabled?: boolean; title: string; compact?: boolean; wide?: boolean; drawer?: boolean }>()
const emit = defineEmits<{ cancel: [] }>()
const panel = ref<HTMLDialogElement>()
const headingId = useId()
// 原生模态框管理焦点和键盘导航，支持在编辑窗口上再打开一次确认。
onMounted(() => panel.value?.showModal())
let pressedBackdrop = false
function backdropClick(event: MouseEvent) {
  if (!props.closeDisabled && pressedBackdrop && isBackdropPointer(panel.value, event)) emit('cancel')
  pressedBackdrop = false
}
</script>

<template>
  <Teleport to="body">
    <dialog ref="panel" class="app-dialog" :class="{ compact, wide, drawer }" :aria-labelledby="headingId"
      @pointerdown.capture="pressedBackdrop = isBackdropPointer(panel, $event)" @pointercancel="pressedBackdrop = false"
      @click="backdropClick" @cancel.prevent="!closeDisabled && emit('cancel')">
      <header class="dialog-head"><h2 :id="headingId">{{ title }}</h2>
        <button type="button" class="icon-button" aria-label="关闭" :disabled="closeDisabled" @click="emit('cancel')">×</button>
      </header>
      <slot v-if="drawer" />
      <template v-else>
        <div class="dialog-body"><slot /></div>
        <slot name="feedback" />
        <footer v-if="$slots.actions" class="dialog-actions"><slot name="actions" /></footer>
      </template>
    </dialog>
  </Teleport>
</template>
