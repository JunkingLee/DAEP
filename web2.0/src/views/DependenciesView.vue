<script setup lang="ts">
import { computed } from 'vue';
import { taskStatusMeta } from '../api';
import StatusTag from '../components/StatusTag.vue';
import { appState } from '../store/appStore';

const dependencyEdges = computed(() => {
  const byId = new Map(appState.tasks.map((t) => [t.id, t]));
  const q = appState.searchQuery.trim().toLowerCase();
  const edges: Array<{
    taskId: string;
    taskTitle: string;
    taskStatus: string;
    depId: string;
    depTitle: string;
    depStatus: string;
    depKnown: boolean;
    blocked: boolean;
  }> = [];
  for (const t of appState.tasks) {
    for (const depId of t.dependencies || []) {
      const dep = byId.get(depId);
      const item = {
        taskId: t.id,
        taskTitle: t.title,
        taskStatus: t.status,
        depId,
        depTitle: dep?.title || depId,
        depStatus: dep?.status || 'UNKNOWN',
        depKnown: Boolean(dep),
        blocked: dep ? dep.status !== 'DONE' : false,
      };
      if (
        q &&
        !item.taskTitle.toLowerCase().includes(q) &&
        !item.taskId.toLowerCase().includes(q) &&
        !item.depTitle.toLowerCase().includes(q) &&
        !item.depId.toLowerCase().includes(q)
      ) {
        continue;
      }
      edges.push(item);
    }
  }
  return edges;
});

const svgWidth = 600;
const svgHeight = computed(() => Math.max(160, dependencyEdges.value.length * 72 + 24));
</script>

<template>
  <div class="flex flex-col gap-6">
    <header class="flex flex-col gap-1">
      <h1 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">任务与 Work Package 依赖图</h1>
      <p class="text-[14px] text-light-on-surface-variant">追踪前置依赖、阻塞传播与关键交付顺序</p>
    </header>

    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-5 flex flex-col gap-4">
      <header class="flex items-center justify-between">
        <div>
          <h2 class="text-[18px] font-semibold text-light-on-surface">关键交付链路 (DAG)</h2>
          <p class="text-[13px] text-light-on-surface-variant">点击节点可在任务详情中调整前置依赖关系</p>
        </div>
        <span class="font-mono text-[12px] text-light-on-surface-variant tabular-nums">
          {{ dependencyEdges.length }} 条依赖边
        </span>
      </header>

      <div v-if="!dependencyEdges.length" class="py-10 text-center text-[14px] text-light-on-surface-variant">
        {{ appState.searchQuery.trim() ? '当前筛选条件下无匹配的任务依赖关系。' : '当前项目暂无任务依赖；可在“任务详情”中为任务设置前置依赖。' }}
      </div>

      <div v-else class="overflow-x-auto border border-light-outline-variant rounded bg-light-surface-container-low p-4">
        <svg
          :width="svgWidth"
          :height="svgHeight"
          :viewBox="`0 0 ${svgWidth} ${svgHeight}`"
          aria-label="任务依赖图"
        >
          <defs>
            <marker id="daepDepArrow" markerWidth="8" markerHeight="8" refX="7" refY="3" orient="auto">
              <path d="M0,0 L0,6 L8,3 z" fill="#2563EB" />
            </marker>
          </defs>
          <g
            v-for="(edge, idx) in dependencyEdges"
            :key="`${edge.taskId}-${edge.depId}`"
          >
            <g
              :class="edge.depKnown ? 'cursor-pointer' : 'cursor-default'"
              @click="edge.depKnown && (appState.activeTaskId = edge.depId)"
            >
              <title>前置任务：{{ edge.depTitle }} ({{ edge.depId }}) · {{ edge.depStatus }}</title>
              <rect
                x="20"
                :y="16 + idx * 72"
                width="220"
                height="50"
                rx="8"
                fill="#FFFFFF"
                :stroke="!edge.depKnown ? '#94A3B8' : edge.blocked ? '#DC2626' : '#15803D'"
                stroke-width="1.5"
              />
              <text x="32" :y="37 + idx * 72" font-size="12" font-weight="600" fill="#1E293B">
                {{ edge.depTitle.length > 22 ? `${edge.depTitle.slice(0, 21)}…` : edge.depTitle }}
              </text>
              <text x="32" :y="54 + idx * 72" font-size="11" fill="#475569" font-family="JetBrains Mono, monospace">
                {{ edge.depId }} · {{ edge.depKnown ? edge.depStatus : '未核实' }}
              </text>
            </g>

            <line
              x1="240"
              :y1="41 + idx * 72"
              x2="318"
              :y2="41 + idx * 72"
              stroke="#2563EB"
              stroke-width="1.5"
              marker-end="url(#daepDepArrow)"
            />

            <g
              class="cursor-pointer"
              @click="appState.activeTaskId = edge.taskId"
            >
              <title>下游任务：{{ edge.taskTitle }} ({{ edge.taskId }}) · {{ edge.taskStatus }}</title>
              <rect
                x="324"
                :y="16 + idx * 72"
                width="256"
                height="50"
                rx="8"
                fill="#FFFFFF"
                stroke="#CBD5E1"
                stroke-width="1.5"
              />
              <text x="336" :y="37 + idx * 72" font-size="12" font-weight="600" fill="#1E293B">
                {{ edge.taskTitle.length > 26 ? `${edge.taskTitle.slice(0, 25)}…` : edge.taskTitle }}
              </text>
              <text x="336" :y="54 + idx * 72" font-size="11" fill="#475569" font-family="JetBrains Mono, monospace">
                {{ edge.taskId }} · {{ edge.taskStatus }}
              </text>
            </g>
          </g>
        </svg>
      </div>
    </section>

    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
      <header class="px-5 py-4 border-b border-light-outline-variant flex items-center justify-between">
        <h2 class="text-[18px] font-semibold text-light-on-surface">阻塞依赖明细</h2>
        <span class="text-[12px] text-light-on-surface-variant tabular-nums">
          阻塞中 {{ dependencyEdges.filter((e) => e.blocked).length }} 项
        </span>
      </header>
      <div v-if="!dependencyEdges.length" class="p-8 text-center text-[13px] text-light-on-surface-variant">
        暂无依赖关系明细
      </div>
      <div v-else class="overflow-x-auto focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-light-primary"
        role="region" aria-label="阻塞依赖明细表格" tabindex="0">
        <table class="w-full text-left border-collapse">
          <thead class="bg-light-surface-container-low border-b border-light-outline-variant text-[12px] font-medium text-light-on-surface-variant whitespace-nowrap">
            <tr>
              <th class="py-3 px-4">下游任务</th>
              <th class="py-3 px-4">前置依赖任务</th>
              <th class="py-3 px-4">前置状态</th>
              <th class="py-3 px-4">依赖满足情况</th>
              <th class="py-3 px-4 text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-light-outline-variant text-[13px]">
            <tr v-for="e in dependencyEdges" :key="`${e.taskId}-${e.depId}`" class="hover:bg-light-surface-container-low">
              <td class="py-3 px-4 min-w-[10rem] max-w-[24rem] font-medium text-light-on-surface [overflow-wrap:anywhere]">{{ e.taskTitle }}</td>
              <td class="py-3 px-4 min-w-[10rem] max-w-[24rem] text-light-on-surface-variant [overflow-wrap:anywhere]">{{ e.depTitle }}</td>
              <td class="py-3 px-4">
                <StatusTag :label="e.depKnown ? taskStatusMeta(e.depStatus).label : '未核实'" :tone="e.depKnown ? taskStatusMeta(e.depStatus).tone : 'neutral'" />
              </td>
              <td class="py-3 px-4">
                <StatusTag
                  :label="!e.depKnown ? '未核实依赖' : e.blocked ? '阻塞中（未完成）' : '已满足'"
                  :tone="!e.depKnown ? 'neutral' : e.blocked ? 'error' : 'success'"
                  :icon="!e.depKnown ? 'help_outline' : e.blocked ? 'block' : 'check_circle'"
                />
              </td>
              <td class="py-3 px-4 text-right whitespace-nowrap">
                <button
                  type="button"
                  class="shrink-0 whitespace-nowrap text-[12px] font-medium text-light-primary hover:underline"
                  @click="appState.activeTaskId = e.taskId"
                >
                  查看任务
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
