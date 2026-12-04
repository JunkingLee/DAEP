<script setup lang="ts">
import { onMounted, onUnmounted } from 'vue';

const props = withDefaults(
  defineProps<{
    open: boolean;
    title: string;
    subtitle?: string;
    maxWidthClass?: string;
  }>(),
  {
    subtitle: '',
    maxWidthClass: 'max-w-3xl',
  }
);

const emit = defineEmits<{
  close: [];
}>();

function handleKeydown(e: KeyboardEvent) {
  if (e.key === 'Escape' && props.open) {
    emit('close');
  }
}

onMounted(() => window.addEventListener('keydown', handleKeydown));
onUnmounted(() => window.removeEventListener('keydown', handleKeydown));
</script>

<template>
  <div
    v-if="open"
    class="fixed inset-0 z-50 flex items-center justify-center bg-light-on-surface/45 p-4"
    role="dialog"
    aria-modal="true"
    @click.self="emit('close')"
  >
    <div
      class="w-full bg-light-surface-container-lowest border border-light-outline-variant rounded-lg flex flex-col max-h-[90vh] overflow-hidden"
      :class="maxWidthClass"
    >
      <header class="px-6 py-4 border-b border-light-outline-variant flex items-center justify-between gap-4 shrink-0 bg-light-surface-container-lowest">
        <div class="min-w-0">
          <h2 class="text-[18px] leading-[26px] font-semibold text-light-on-surface truncate">{{ title }}</h2>
          <p v-if="subtitle" class="text-[13px] text-light-on-surface-variant truncate mt-0.5">{{ subtitle }}</p>
        </div>
        <button
          type="button"
          aria-label="关闭窗口"
          class="inline-flex items-center justify-center w-9 h-9 rounded bg-light-surface-container-lowest text-light-on-surface-variant border border-light-outline-variant hover:bg-light-surface-container-low hover:text-light-on-surface transition-colors duration-100 shrink-0"
          @click="emit('close')"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">close</span>
        </button>
      </header>
      <div class="p-6 overflow-y-auto flex-1">
        <slot />
      </div>
    </div>
  </div>
</template>
