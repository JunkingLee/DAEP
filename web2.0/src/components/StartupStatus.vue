<script setup lang="ts">
import { appState, retryStartup, type StartupSection } from '../store/appStore';

defineProps<{ section: StartupSection; label: string }>();
</script>

<template>
  <div
    v-if="appState.startup[section] !== 'ready'"
    :data-testid="'startup-' + section"
    :role="appState.startup[section] === 'error' ? 'alert' : 'status'"
    class="my-2 rounded border border-light-outline-variant bg-light-surface-container-low px-3 py-2 text-sm text-light-on-surface"
  >
    <template v-if="appState.startup[section] === 'error'">
      {{ label }}暂时无法加载。
      <button class="font-medium text-light-primary underline" type="button" @click="retryStartup(section)">重试</button>
    </template>
    <template v-else>正在加载{{ label }}…</template>
  </div>
</template>
