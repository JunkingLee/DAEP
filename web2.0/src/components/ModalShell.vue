<script setup lang="ts">
import { ref, watch, nextTick } from 'vue';

const props = withDefaults(
  defineProps<{
    open: boolean;
    drawer?: boolean;
    wide?: boolean;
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

const dialog = ref<HTMLElement>();
watch(dialog, (node, _, cleanup) => {
  if (!node) return;
  const previous = document.activeElement;
  node.focus({preventScroll:true});
  function handleKeydown(e: KeyboardEvent) {
    const stack = document.querySelectorAll('[aria-modal="true"]');
    if (stack[stack.length-1] !== node || e.defaultPrevented) return;
    if (e.key === 'Escape' && !e.isComposing) {
      e.preventDefault();
      emit('close');
    }
    if (e.key !== 'Tab') return;
    const controls = Array.from(node!.querySelectorAll<HTMLElement>(
      'a[href],button,input,select,textarea,summary,[tabindex="0"]'
    )).filter(el => el.tabIndex >= 0 && !el.matches(':disabled') && el.getClientRects().length);
    const first = controls[0];
    const last = controls[controls.length-1];
    const active = document.activeElement;
    if (active === node || !node!.contains(active) || active === (e.shiftKey ? first : last)) {
      e.preventDefault();
      (e.shiftKey ? last : first)?.focus();
    }
  }
  window.addEventListener('keydown',handleKeydown);
  cleanup(() => {
    window.removeEventListener('keydown',handleKeydown);
    nextTick(() => {
      if (previous instanceof HTMLElement && previous.isConnected && document.activeElement === document.body) {
        previous.focus({preventScroll:true});
      }
    });
  });
});
</script>

<template>
  <div
    v-if="open"
    ref="dialog"
    tabindex="-1"
    class="fixed inset-0 z-50 flex items-center justify-center bg-light-on-surface/45 p-4"
    :class="{'task-drawer': drawer, 'workflow-wide': wide}"
    :aria-label="title"
    role="dialog"
    aria-modal="true"
    @click.self="emit('close')"
  >
    <div
      class="w-full min-w-0 bg-light-surface-container-lowest border border-light-outline-variant rounded-lg flex flex-col max-h-[90dvh] overflow-hidden"
      :class="[maxWidthClass,wide?'wide-shell':'']"
    >
      <header class="px-6 py-4 border-b border-light-outline-variant flex items-center justify-between gap-4 shrink-0 bg-light-surface-container-lowest">
        <div class="min-w-0">
          <h2 class="text-[18px] leading-[26px] font-semibold text-light-on-surface [overflow-wrap:anywhere]">{{ title }}</h2>
          <p v-if="subtitle" class="text-[13px] text-light-on-surface-variant [overflow-wrap:anywhere] mt-0.5">{{ subtitle }}</p>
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
      <div class="modal-body p-6 min-w-0 min-h-0 overflow-y-auto overscroll-contain flex-1 [overflow-wrap:anywhere]" :class="{'wide-body':wide}">
        <slot />
      </div>
    </div>
  </div>
</template>

<style scoped>
.modal-body :deep(select),.modal-body :deep(input),.modal-body :deep(textarea){max-width:100%}
.workflow-wide{padding:8px}.wide-shell{max-height:calc(100dvh - 16px);width:100%;max-width:none}.wide-shell>header{padding:10px 16px}.wide-body{padding:12px 16px;min-height:0}
@media(max-width:900px){.workflow-wide{padding:0}.wide-shell{max-height:100dvh;border-radius:0}.wide-body{padding:8px}}
</style>
