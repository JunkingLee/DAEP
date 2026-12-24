<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue';
import ModalShell from '../ModalShell.vue';
import {
  api,
  appState,
  canCreateWorkItems,
  isProjectClosed,
  loadProjects,
  refreshCurrentProject,
  selectProject,
  showToast,
} from '../../store/appStore';

const busy = ref(false);

// Create Project
const projForm = reactive({ name: '', description: '' });
watch(
  () => appState.modals.createProject,
  (open) => {
    if (open) {
      projForm.name = '';
      projForm.description = '';
    }
  }
);
async function submitProject() {
  if (!projForm.name.trim()) return;
  busy.value = true;
  try {
    const created = await api<{ id: string }>('/api/v1/projects', {
      method: 'POST',
      body: JSON.stringify(projForm),
    });
    await loadProjects();
    appState.modals.createProject = false;
    await selectProject(created.id);
    showToast('项目已创建并切换', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建项目失败', 'error');
  } finally {
    busy.value = false;
  }
}

// Create Requirement
const reqForm = reactive({ title: '', description: '', criteriaText: '' });
watch(
  () => appState.modals.createRequirement,
  (open) => {
    if (open) {
      reqForm.title = '';
      reqForm.description = '';
      reqForm.criteriaText = '';
    }
  }
);
async function submitRequirement() {
  if (!canCreateWorkItems.value || !appState.selectedProjectId || !reqForm.title.trim() || isProjectClosed.value) return;
  busy.value = true;
  try {
    const criteria = reqForm.criteriaText
      .split('\n')
      .map((s) => s.trim())
      .filter(Boolean);
    await api('/api/v1/requirements', {
      method: 'POST',
      body: JSON.stringify({
        project_id: appState.selectedProjectId,
        title: reqForm.title.trim(),
        description: reqForm.description.trim(),
        acceptance_criteria: criteria,
      }),
    });
    appState.modals.createRequirement = false;
    await refreshCurrentProject();
    showToast('需求已创建', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建需求失败', 'error');
  } finally {
    busy.value = false;
  }
}

import type { WorkflowVersion } from '../../types';
const workflowVersions = ref<WorkflowVersion[]>([]);
watch(() => appState.modals.createTask && appState.selectedProjectId, async project => {
  workflowVersions.value = [];
  taskForm.workflow_version_id = '';
  if (!project) return;
  try {
    const data = await api<{items: WorkflowVersion[]}>(`/api/v1/projects/${project}/workflow-versions`);
    if (project === appState.selectedProjectId) workflowVersions.value = data.items;
  } catch (error) {
    showToast(error instanceof Error ? error.message : '版本加载失败', 'error');
  }
});
const taskForm = reactive({
  workflow_version_id: '',
  requirement_id: '',
  title: '',
  description: '',
  assignee_member_ids: [] as string[],
  dependencies: [] as string[],
});
watch(
  () => appState.modals.createTask,
  (open) => {
    if (open) {
      taskForm.requirement_id = appState.requirements[0]?.id || '';
      taskForm.title = '';
      taskForm.description = '';
      taskForm.assignee_member_ids = [];
      taskForm.dependencies = [];
    }
  }
);
function toggleArrayItem(arr: string[], id: string) {
  const idx = arr.indexOf(id);
  if (idx >= 0) arr.splice(idx, 1);
  else arr.push(id);
}
async function submitTask() {
  if (!canCreateWorkItems.value || !taskForm.requirement_id || !taskForm.title.trim() || isProjectClosed.value) return;
  busy.value = true;
  try {
    await api('/api/v1/tasks', {
      method: 'POST',
      body: JSON.stringify({
        requirement_id: taskForm.requirement_id,
        workflow_version_id: taskForm.workflow_version_id || undefined,
        title: taskForm.title.trim(),
        description: taskForm.description.trim(),
        assignee_member_ids: taskForm.assignee_member_ids,
        dependencies: taskForm.dependencies,
      }),
    });
    appState.modals.createTask = false;
    await refreshCurrentProject();
    showToast('任务已创建', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建任务失败', 'error');
  } finally {
    busy.value = false;
  }
}

// Create Work Package
const wpForm = reactive({
  parent_task_id: '',
  title: '',
  description: '',
  assignee_member_id: '',
  agent_name: '',
  sla_due_at: '',
});

const availableWpAgents = computed(() => {
  const pid = appState.selectedProjectId;
  const bound = appState.projectAgents.filter((pa) => !pid || pa.project_id === pid);
  if (!wpForm.assignee_member_id) return bound;
  const owned = bound.filter((pa) => pa.member_id === wpForm.assignee_member_id);
  const others = bound.filter((pa) => pa.member_id !== wpForm.assignee_member_id);
  return [...owned, ...others];
});

watch(
  () => appState.modals.createWorkPackage,
  (open) => {
    if (open) {
      wpForm.parent_task_id = appState.modals.createWorkPackageParentId || appState.tasks[0]?.id || '';
      wpForm.title = '';
      wpForm.description = '';
      wpForm.assignee_member_id = appState.projectMembers[0]?.id || appState.me?.id || '';
      const firstMemberAgent = appState.projectAgents.find(
        (pa) => pa.member_id === wpForm.assignee_member_id
      );
      wpForm.agent_name = firstMemberAgent?.agent_name || '';
      wpForm.sla_due_at = '';
    }
  }
);

watch(
  () => wpForm.assignee_member_id,
  (mid) => {
    if (!appState.modals.createWorkPackage) return;
    const match = appState.projectAgents.find((pa) => pa.member_id === mid);
    if (match) {
      wpForm.agent_name = match.agent_name;
    } else if (!appState.projectAgents.some((pa) => pa.agent_name === wpForm.agent_name)) {
      wpForm.agent_name = '';
    }
  }
);

async function submitWorkPackage() {
  if (!wpForm.parent_task_id || !wpForm.title.trim() || !wpForm.assignee_member_id || isProjectClosed.value) return;
  busy.value = true;
  try {
    await api(`/api/v1/tasks/${wpForm.parent_task_id}/work-packages`, {
      method: 'POST',
      body: JSON.stringify({
        title: wpForm.title.trim(),
        description: wpForm.description.trim(),
        assignee_member_id: wpForm.assignee_member_id,
        agent_name: wpForm.agent_name.trim(),
        sla_due_at: wpForm.sla_due_at ? new Date(wpForm.sla_due_at).toISOString() : null,
      }),
    });
    appState.modals.createWorkPackage = false;
    await refreshCurrentProject();
    showToast('Work Package 已拆解创建', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建 Work Package 失败', 'error');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <!-- 1. Create Project -->
  <ModalShell
    :open="appState.modals.createProject"
    title="新建项目"
    subtitle="在当前租户下创建独立的治理、需求与任务协作空间"
    max-width-class="max-w-lg"
    @close="appState.modals.createProject = false"
  >
    <form class="space-y-4" @submit.prevent="submitProject">
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">项目名称 *</label>
        <input
          v-model="projForm.name"
          type="text"
          required
          placeholder="例如：DAEP v2.0 控制台升级"
          class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]"
        />
      </div>
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">项目目标描述</label>
        <textarea
          v-model="projForm.description"
          rows="3"
          placeholder="简述核心交付目标、质量范围与协作约束…"
          class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]"
        />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createProject = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !projForm.name.trim()" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '创建中…' : '创建项目' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 2. Create Requirement -->
  <ModalShell
    :open="appState.modals.createRequirement && canCreateWorkItems && !isProjectClosed"
    title="新建项目需求 (Requirement)"
    subtitle="定义业务目标及结构化验收标准条目"
    max-width-class="max-w-xl"
    @close="appState.modals.createRequirement = false"
  >
    <form class="space-y-4" @submit.prevent="submitRequirement">
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">需求标题 *</label>
        <input
          v-model="reqForm.title"
          type="text"
          required
          placeholder="例如：支持任务级协作会话与提案审批"
          class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]"
        />
      </div>
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">需求说明</label>
        <textarea
          v-model="reqForm.description"
          rows="3"
          placeholder="补充功能背景、接口约定或边界条件…"
          class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]"
        />
      </div>
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">验收标准（每行一条）</label>
        <textarea
          v-model="reqForm.criteriaText"
          rows="4"
          placeholder="1. 支持发送协作消息与暂停/关闭会话&#10;2. 支持协作提案采纳与拒绝决策"
          class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]"
        />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createRequirement = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !reqForm.title.trim() || isProjectClosed" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '创建中…' : '创建需求' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 3. Create Task -->
  <ModalShell
    :open="appState.modals.createTask && canCreateWorkItems && !isProjectClosed"
    title="新建执行任务 (Task)"
    subtitle="关联所属需求、指定负责人并设置前置依赖任务"
    max-width-class="max-w-2xl"
    @close="appState.modals.createTask = false"
  >
    <form class="space-y-4" @submit.prevent="submitTask">
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1">关联需求 *</label>
          <select v-model="taskForm.requirement_id" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option v-for="r in appState.requirements" :key="r.id" :value="r.id">{{ r.title }}</option>
          </select>
        </div>
        <div>
          <label v-if="workflowVersions.length" class="block text-xs mb-3">工作流版本
            <select v-model="taskForm.workflow_version_id" class="mt-1 w-full h-9 px-2 border rounded border-light-outline-variant">
              <option value="">项目当前配置</option>
              <option v-for="v in workflowVersions" :key="v.id" :value="v.id">v{{v.version_number}} · {{v.stages.map(s => s.name).join(' / ')}}</option>
            </select>
          </label>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1">任务标题 *</label>
          <input
            v-model="taskForm.title"
            type="text"
            required
            placeholder="例如：实现质量门禁策略表单与校验"
            class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]"
          />
        </div>
      </div>

      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">任务描述</label>
        <textarea v-model="taskForm.description" rows="2" class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]" />
      </div>

      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <div>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1.5">指派执行成员（可多选）</label>
          <div class="max-h-36 overflow-y-auto border border-light-outline-variant rounded p-2 space-y-1">
            <label v-for="m in appState.projectMembers" :key="m.id" class="flex items-center gap-2 text-[12px] px-1.5 py-1 rounded hover:bg-light-surface-container-low cursor-pointer">
              <input type="checkbox" :checked="taskForm.assignee_member_ids.includes(m.id)" class="accent-light-primary" @change="toggleArrayItem(taskForm.assignee_member_ids, m.id)" />
              <span>{{ m.name }} ({{ m.username }})</span>
            </label>
          </div>
        </div>
        <div>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1.5">前置依赖任务（可多选）</label>
          <div class="max-h-36 overflow-y-auto border border-light-outline-variant rounded p-2 space-y-1">
            <div v-if="!appState.tasks.length" class="text-[12px] text-light-on-surface-variant p-1">项目暂无已有任务</div>
            <label v-for="t in appState.tasks" :key="t.id" class="flex items-center gap-2 text-[12px] px-1.5 py-1 rounded hover:bg-light-surface-container-low cursor-pointer">
              <input type="checkbox" :checked="taskForm.dependencies.includes(t.id)" class="accent-light-primary" @change="toggleArrayItem(taskForm.dependencies, t.id)" />
              <span class="truncate">{{ t.title }}</span>
            </label>
          </div>
        </div>
      </div>

      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createTask = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !taskForm.requirement_id || !taskForm.title.trim() || isProjectClosed" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '创建中…' : '创建任务' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 4. Create Work Package -->
  <ModalShell
    :open="appState.modals.createWorkPackage"
    title="拆解子 Work Package"
    subtitle="将父任务拆分为可独立追踪 SLA 与已绑定 Agent 执行的工作包"
    max-width-class="max-w-xl"
    @close="appState.modals.createWorkPackage = false"
  >
    <form class="space-y-4" @submit.prevent="submitWorkPackage">
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">所属父任务 *</label>
        <select v-model="wpForm.parent_task_id" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
          <option v-for="t in appState.tasks" :key="t.id" :value="t.id">{{ t.title }}</option>
        </select>
      </div>
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">Work Package 标题 *</label>
        <input v-model="wpForm.title" type="text" required placeholder="例如：单元测试覆盖率补齐" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1">负责成员 *</label>
          <select v-model="wpForm.assignee_member_id" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
        </div>
        <div>
          <label class="block text-[12px] font-medium text-light-on-surface mb-1">关联已绑定 Agent（可选）</label>
          <select
            v-model="wpForm.agent_name"
            class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]"
          >
            <option value="">暂不指定 Agent</option>
            <option v-for="ag in availableWpAgents" :key="ag.id" :value="ag.agent_name">
              {{ ag.agent_name }} ({{ ag.member_name }})
            </option>
          </select>
          <p v-if="!availableWpAgents.length" class="text-[11px] text-light-on-surface-variant mt-1">
            当前项目暂无已绑定 Agent，可在「我的 Agent」中绑定。
          </p>
        </div>
      </div>
      <div>
        <label class="block text-[12px] font-medium text-light-on-surface mb-1">SLA 截止时间（可选）</label>
        <input v-model="wpForm.sla_due_at" type="datetime-local" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createWorkPackage = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !wpForm.parent_task_id || !wpForm.title.trim() || isProjectClosed" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '创建中…' : '创建 Work Package' }}
        </button>
      </div>
    </form>
  </ModalShell>
</template>
