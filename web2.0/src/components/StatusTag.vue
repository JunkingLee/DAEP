<script setup lang="ts">
import { computed } from 'vue';

const props = withDefaults(
  defineProps<{
    label: string;
    tone?: 'neutral' | 'primary' | 'secondary' | 'success' | 'warning' | 'error';
    icon?: string;
  }>(),
  {
    tone: 'neutral',
    icon: '',
  }
);

const toneClasses = computed(() => {
  switch (props.tone) {
    case 'primary':
      return 'bg-light-on-primary-container text-light-primary border-light-primary/20';
    case 'secondary':
      return 'bg-light-secondary-container text-light-on-secondary-container border-light-secondary/20';
    case 'success':
      return 'bg-success-container text-on-success-container border-success/20';
    case 'warning':
      return 'bg-warning-container text-on-warning-container border-warning/20';
    case 'error':
      return 'bg-light-error-container text-light-on-error-container border-light-error/20';
    default:
      return 'bg-light-surface-container-low text-light-on-surface-variant border-light-outline-variant';
  }
});
</script>

<template>
  <span
    role="status"
    class="inline-flex items-center gap-1 px-2 py-0.5 rounded-sm border text-[11px] font-medium whitespace-nowrap shrink-0"
    :class="toneClasses"
  >
    <span v-if="icon" class="material-symbols-outlined text-[13px]" aria-hidden="true">{{ icon }}</span>
    <span>{{ label }}</span>
  </span>
</template>
