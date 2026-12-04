<script setup lang="ts">
import { computed, ref } from 'vue';
import { formatTime, projectRoleLabel } from '../api';
import StatusTag from '../components/StatusTag.vue';
import { appState, navigateTo, selectProject } from '../store/appStore';

const filterStatus = ref<'ALL' | 'ACTIVE' | 'CLOSED'>('ALL');

const filteredProjects = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  return appState.projects.filter((p) => {
    if (filterStatus.value !== 'ALL' && p.status !== filterStatus.value) return false;
    if (
      q &&
      !p.name.toLowerCase().includes(q) &&
      !p.id.toLowerCase().includes(q) &&
      !(p.description || '').toLowerCase().includes(q)
    ) {
      return false;
    }
    return true;
  });
});

async function openProject(pid: string) {
  await selectProject(pid);
  navigateTo('overview');
}
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">我的项目 (Project Portfolio)</h1>
        <p class="text-[14px] text-light-on-surface-variant">多项目上下文切换 · 项目级角色与租户隔离</p>
      </div>
      <div class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap shrink-0"
          @click="appState.modals.createProject = true"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">add</span>
          <span>创建新项目</span>
        </button>
      </div>
    </header>

    <!-- Status Filter Tabs -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
        <button
          v-for="tab in ([['ALL', '全部'], ['ACTIVE', '进行中'], ['CLOSED', '已收口']] as const)"
          :key="tab[0]"
          type="button"
          class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors duration-100 whitespace-nowrap"
          :class="filterStatus === tab[0] ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
          @click="filterStatus = tab[0]"
        >
          {{ tab[1] }}
        </button>
      </div>
      <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">
        共 {{ filteredProjects.length }} 个项目
      </span>
    </div>

    <!-- Empty State -->
    <div
      v-if="!filteredProjects.length"
      class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-12 text-center flex flex-col items-center gap-3"
    >
      <span class="material-symbols-outlined text-[32px] text-light-outline" aria-hidden="true">folder_open</span>
      <p class="text-[15px] font-medium text-light-on-surface">当前没有匹配的项目</p>
      <p class="text-[13px] text-light-on-surface-variant">
        {{ appState.searchQuery.trim() ? '请尝试调整顶部全局搜索关键词。' : '点击右上角“创建新项目”，你会自动成为该项目的 Owner。' }}
      </p>
      <button
        v-if="!appState.searchQuery.trim()"
        type="button"
        class="mt-1 px-4 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium"
        @click="appState.modals.createProject = true"
      >
        创建第一个项目
      </button>
    </div>

    <!-- Portfolio Grid -->
    <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-5">
      <article
        v-for="p in filteredProjects"
        :key="p.id"
        class="bg-light-surface-container-lowest border rounded-lg p-5 flex flex-col justify-between gap-4 hover:border-light-primary transition-colors duration-100 cursor-pointer"
        :class="p.id === appState.selectedProjectId ? 'border-light-primary ring-1 ring-light-primary/20' : 'border-light-outline-variant'"
        @click="openProject(p.id)"
      >
        <div class="flex flex-col gap-3">
          <div class="flex items-start justify-between gap-3">
            <div class="flex items-center gap-3 min-w-0">
              <div class="w-10 h-10 rounded bg-light-on-primary-container text-light-primary flex items-center justify-center font-semibold text-[16px] shrink-0">
                {{ p.name.slice(0, 1).toUpperCase() }}
              </div>
              <div class="min-w-0">
                <h2 class="text-[16px] font-semibold text-light-on-surface truncate">{{ p.name }}</h2>
                <p class="font-mono text-[12px] text-light-on-surface-variant truncate">{{ p.id }}</p>
              </div>
            </div>
            <StatusTag
              :label="p.status === 'CLOSED' ? '已收口' : '进行中'"
              :tone="p.status === 'CLOSED' ? 'warning' : 'success'"
              :icon="p.status === 'CLOSED' ? 'lock' : 'check_circle'"
            />
          </div>

          <p class="text-[13px] text-light-on-surface-variant line-clamp-2">
            {{ p.description || '暂无项目描述' }}
          </p>
        </div>

        <div class="pt-3 border-t border-light-outline-variant flex items-center justify-between text-[12px] text-light-on-surface-variant">
          <span>角色：{{ projectRoleLabel(p.project_role) }}</span>
          <span class="font-mono tabular-nums">{{ formatTime(p.created_at) }}</span>
        </div>
      </article>
    </div>
  </div>
</template>
