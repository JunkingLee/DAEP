<script setup lang="ts">
import { computed, ref } from 'vue';
import { attention, orderKanban, type KanbanMode } from '../kanbanOrdering';
import { formatTime, taskStatusMeta, workflowNodeTypeMeta } from '../api';
import StatusTag from '../components/StatusTag.vue';
import {
  appState,
  canCreateWorkItems,
  currentProject,
  isProjectClosed,
} from '../store/appStore';

const activeTab = computed({get:()=>appState.workViewTab,set:v=>{appState.workViewTab=v}});

interface KanbanLane {
  key: string;
  label: string;
  nodeType?: string;
}

const lanes = computed<KanbanLane[]>(() => {
  const wfStages = [...(appState.workflow?.stages || [])].sort((a, b) => a.order - b.order);
  const result: KanbanLane[] = wfStages.length
    ? wfStages.map((s) => ({
        key: s.key,
        label: s.name || s.key,
        nodeType: s.node_type,
      }))
    : [
        { key: 'READY', label: '待开始', nodeType: 'MILESTONE' },
        { key: 'IN_PROGRESS', label: '开发中', nodeType: 'AGENT' },
        { key: 'BLOCKED', label: '阻塞中' },
        { key: 'REVIEW', label: '待审核', nodeType: 'HUMAN_GATE' },
        { key: 'DONE', label: '已完成', nodeType: 'MILESTONE' },
      ];

  if (!result.some((l) => l.key === 'BLOCKED')) {
    const reviewIdx = result.findIndex((l) => l.key === 'REVIEW');
    const doneIdx = result.findIndex((l) => l.key === 'DONE');
    const insertAt = reviewIdx >= 0 ? reviewIdx : doneIdx >= 0 ? doneIdx : result.length;
    result.splice(insertAt, 0, { key: 'BLOCKED', label: '阻塞中' });
  }

  for (const t of appState.tasks) {
    if (!result.some((l) => l.key === t.status)) {
      const meta = taskStatusMeta(t.status, wfStages);
      result.push({ key: t.status, label: meta.label });
    }
  }
  return result;
});

const queryText = computed(() => appState.searchQuery.trim().toLowerCase());

const sortMode=ref<KanbanMode>('recommended');
const taskIndex=computed(()=>new Map(appState.tasks.map(t=>[t.id,t])));
function laneTasks(status: string) {
  return orderKanban(appState.tasks.filter((t) => {
    if (t.status !== status) return false;
    if (!queryText.value) return true;
    return (
      t.title.toLowerCase().includes(queryText.value) ||
      t.id.toLowerCase().includes(queryText.value)
    );
  }),taskIndex.value,sortMode.value);
}

const filteredRequirements = computed(() => {
  if (!queryText.value) return appState.requirements;
  return appState.requirements.filter(
    (req) =>
      req.title.toLowerCase().includes(queryText.value) ||
      req.id.toLowerCase().includes(queryText.value) ||
      (req.description || '').toLowerCase().includes(queryText.value)
  );
});
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col md:flex-row md:items-end justify-between gap-4">
      <div class="flex flex-col gap-1">
        <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">工作与任务看板</h1>
        <p class="text-[14px] text-light-on-surface-variant">
          {{ currentProject?.name || '未选择项目' }}
          <span aria-hidden="true"> · </span>
          {{ appState.workflow?.template_name ? `${appState.workflow.template_name} · ` : '' }}{{ lanes.length }} 阶段交付流转与交付证据
        </p>
      </div>
      <div v-if="canCreateWorkItems && !isProjectClosed" class="flex flex-wrap items-center gap-2.5 shrink-0">
        <button
          type="button"
          class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface hover:bg-light-surface-container-low text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
          @click="appState.modals.createRequirement = true"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">playlist_add</span>
          <span>新建正式需求</span>
        </button>
        <button
          type="button"
          class="px-3.5 py-2 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container text-[13px] font-medium inline-flex items-center gap-1.5 whitespace-nowrap"
          @click="appState.modals.createTask = true"
        >
          <span class="material-symbols-outlined text-[18px]" aria-hidden="true">add</span>
          <span>新建任务</span>
        </button>
      </div>
    </header>

    <div
      v-if="isProjectClosed"
      class="p-3.5 rounded-lg border border-warning/30 bg-warning-container text-on-warning-container text-[13px] flex items-center gap-2"
    >
      <span class="material-symbols-outlined text-[18px]" aria-hidden="true">lock</span>
      <span>当前项目已收口（CLOSED），任务看板与需求验收均处于只读查看模式。</span>
    </div>

    <!-- View Tabs -->
    <div class="flex flex-wrap items-center justify-between gap-3">
      <div class="inline-flex items-center gap-1 p-1 rounded bg-light-surface-container-low border border-light-outline-variant">
        <button
          type="button"
          class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors duration-100 whitespace-nowrap"
          :class="activeTab === 'kanban' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
          @click="activeTab = 'kanban'"
        >
          任务看板 ({{ appState.tasks.length }})
        </button>
        <button
          type="button"
          class="px-3 py-1.5 rounded-sm text-[12px] font-medium transition-colors duration-100 whitespace-nowrap"
          :class="activeTab === 'requirements' ? 'bg-light-surface-container-lowest text-light-primary' : 'text-light-on-surface-variant hover:text-light-on-surface'"
          @click="activeTab = 'requirements'"
        >
          需求列表与验收 ({{ filteredRequirements.length }})
        </button>
      </div>
      <label v-if="activeTab === 'kanban'" class="flex flex-wrap items-center gap-2 text-xs text-light-on-surface-variant">
        列内排序 <select v-model="sortMode" aria-label="列内排序" class="rounded border border-light-outline-variant bg-light-surface-container-lowest p-2">
          <option value="recommended">需关注优先</option><option value="created">创建时间（新→旧）</option>
        </select>
        <span>按当前已知事实；同级未完成任务无可靠等待时间时，创建较早优先；终态最近在前</span>
      </label>
    </div>

    <!-- Dynamic Kanban Board -->
    <div
      class="lanes"
      v-if="activeTab === 'kanban'"
      :class="
        lanes.length <= 5
          ? 'grid grid-cols-1 md:grid-cols-2 xl:grid-cols-5 gap-4 items-start'
          : 'flex gap-4 overflow-x-auto pb-2 items-start'
      "
    >
      <section
        v-for="lane in lanes"
        :key="lane.key"
        class="bg-light-surface-container-low border border-light-outline-variant rounded-lg p-3 flex flex-col gap-3 min-h-[340px]"
        :class="lanes.length > 5 ? 'min-w-[245px] w-[260px] shrink-0' : 'min-w-0'"
      >
        <header class="px-1 flex items-start justify-between gap-2">
          <div class="min-w-0">
            <h2 class="text-[13px] font-semibold text-light-on-surface [overflow-wrap:anywhere]">{{ lane.label }}</h2>
            <div class="text-[11px] font-mono text-light-on-surface-variant [overflow-wrap:anywhere]">
              {{ lane.key }}
              <span v-if="lane.nodeType"> · {{ workflowNodeTypeMeta(lane.nodeType).shortLabel }}</span>
            </div>
          </div>
          <span class="font-mono text-[12px] text-light-on-surface-variant tabular-nums shrink-0">
            {{ laneTasks(lane.key).length }}
          </span>
        </header>

        <div class="flex min-w-0 flex-col gap-2.5">
          <div
            v-if="!laneTasks(lane.key).length"
            class="py-8 text-center text-[12px] text-light-on-surface-variant"
          >
            暂无任务
          </div>
          <article
            v-for="task in laneTasks(lane.key)"
            :key="task.id"
            class="bg-light-surface-container-lowest border border-light-outline-variant rounded p-3.5 flex min-w-0 flex-col gap-2.5 [overflow-wrap:anywhere] hover:border-light-primary cursor-pointer transition-colors duration-100"
            tabindex="0"
            @keydown.enter.self="appState.activeTaskId = task.id"
            @keydown.space.self.prevent="appState.activeTaskId = task.id"
            @click="appState.activeTaskId = task.id"
          >
            <div class="flex items-start justify-between gap-2">
              <h3 class="text-[13px] font-semibold text-light-on-surface min-w-0 leading-snug">{{ task.title }}</h3>
            </div>
            <p v-if="sortMode==='recommended' && attention(task,taskIndex).label" data-testid="kanban-attention" class="text-[11px] font-medium text-light-on-surface-variant">{{ attention(task,taskIndex).label }}</p>
            <div class="text-[11px] font-mono text-light-on-surface-variant flex items-center justify-between">
              <span>{{ task.id }}</span>
              <span class="tabular-nums">{{ task.progress }}%</span>
            </div>
            <div class="h-1.5 rounded-full bg-light-surface-container-low overflow-hidden">
              <div class="h-full bg-light-primary rounded-full" :style="{ width: `${task.progress}%` }" />
            </div>
            <div class="flex items-center justify-between gap-2 text-[11px] text-light-on-surface-variant pt-1 border-t border-light-outline-variant/60">
              <span class="min-w-0 [overflow-wrap:anywhere]">{{ (task.assignees || []).map((a) => a.name).join('、') || '待分配' }}</span>
              <span v-if="task.dependencies?.length" class="font-mono shrink-0">依赖 {{ task.dependencies.length }}</span>
            </div>
          </article>
        </div>
      </section>
    </div>

    <!-- Requirements & Acceptance List -->
    <div v-else class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
      <div v-if="!filteredRequirements.length" class="p-10 text-center flex flex-col items-center gap-3">
        <p class="text-[14px] text-light-on-surface-variant">
          {{ queryText ? '没有匹配的需求条目' : '当前项目暂无需求' }}
        </p>
        <button
          v-if="!queryText && canCreateWorkItems && !isProjectClosed"
          type="button"
          class="px-4 py-2 rounded bg-light-primary text-light-on-primary text-[13px] font-medium"
          @click="appState.modals.createRequirement = true"
        >
          创建第一个正式需求
        </button>
      </div>
      <div v-else class="divide-y divide-light-outline-variant">
        <div
          v-for="req in filteredRequirements"
          :key="req.id"
          class="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4"
        >
          <div class="min-w-0 flex flex-col gap-1 [overflow-wrap:anywhere]">
            <div class="flex flex-wrap items-center gap-2.5">
              <h3 class="min-w-0 text-[15px] font-semibold text-light-on-surface">{{ req.title }}</h3>
              <StatusTag
                :label="req.status === 'ACCEPTED' ? '已验收' : req.status === 'REJECTED' ? '已退回' : '进行中'"
                :tone="req.status === 'ACCEPTED' ? 'success' : req.status === 'REJECTED' ? 'error' : 'primary'"
                :icon="req.status === 'ACCEPTED' ? 'verified' : req.status === 'REJECTED' ? 'cancel' : 'schedule'"
              />
            </div>
            <p class="text-[13px] text-light-on-surface-variant">
              {{ req.description || '无详细描述' }}
            </p>
            <div class="text-[12px] text-light-on-surface-variant flex flex-wrap items-center gap-2">
              <span class="font-mono">{{ req.id }}</span>
              <span aria-hidden="true">·</span>
              <span class="tabular-nums">验收标准 {{ req.acceptance_criteria.length }} 条</span>
              <span aria-hidden="true">·</span>
              <span class="tabular-nums">关联任务 {{ appState.tasks.filter((t) => t.requirement_id === req.id).length }} 个</span>
              <span aria-hidden="true">·</span>
              <span class="font-mono tabular-nums">{{ formatTime(req.created_at) }}</span>
            </div>
          </div>

          <div class="flex items-center gap-2 shrink-0">
            <button
              type="button"
              class="px-3.5 py-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium text-light-on-surface hover:bg-light-surface-container-low whitespace-nowrap"
              @click="appState.activeRequirementId = req.id"
            >
              查看验收报告
            </button>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
