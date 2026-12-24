<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { api, appState, currentProjectRole, isAdmin, showToast } from '../store/appStore';

type MemberCandidate = {
  id: string;
  name: string;
  username: string;
  account_role: string;
  already_member: boolean | number;
};
type ProjectMember = {
  id: string;
  name: string;
  username: string;
  account_role: string;
  project_role: string;
  work_function: string;
  joined_at: string;
};

const props = defineProps<{
  projectId: string;
  canGrantManager: boolean;
  canGrantOwner: boolean;
}>();
const candidates = ref<MemberCandidate[]>([]);
const loading = ref(false);
const saving = ref(false);
const error = ref('');
const selectedMemberId = ref('');
const role = ref('member');
const workFunction = ref('developer');
const grantReason = ref('');
const pendingRemoveId = ref('');

const availableCandidates = computed(() => candidates.value.filter(item => !item.already_member));
const roleOptions = computed(() => [
  { value: 'member', label: '项目成员' },
  { value: 'reviewer', label: '审核人员' },
  ...(props.canGrantManager ? [{ value: 'manager', label: '项目经理' }] : []),
  ...(props.canGrantOwner ? [{ value: 'owner', label: '项目 Owner' }] : []),
]);

watch(availableCandidates, rows => {
  if (!rows.some(item => item.id === selectedMemberId.value)) selectedMemberId.value = rows[0]?.id || '';
}, { immediate: true });

async function loadMembers() {
  loading.value = true;
  error.value = '';
  try {
    const [candidateRows, memberRows] = await Promise.all([
      api<MemberCandidate[]>(`/api/v1/projects/${props.projectId}/member-candidates`),
      api<ProjectMember[]>(`/api/v1/projects/${props.projectId}/members`),
    ]);
    candidates.value = candidateRows;
    appState.projectMembers = memberRows;
  } catch (err) {
    error.value = err instanceof Error ? err.message : '加载项目成员失败';
  } finally {
    loading.value = false;
  }
}

async function addMember() {
  if (!selectedMemberId.value || (role.value === 'manager' && !grantReason.value.trim())) return;
  saving.value = true;
  try {
    await api(`/api/v1/projects/${props.projectId}/members`, {
      method: 'POST',
      body: JSON.stringify({
        member_id: selectedMemberId.value,
        role: role.value,
        work_function: workFunction.value,
        ...(role.value === 'manager' ? { reason: grantReason.value.trim() } : {}),
      }),
    });
    role.value = 'member';
    grantReason.value = '';
    await loadMembers();
    showToast('项目成员已添加', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '添加项目成员失败', 'error');
  } finally {
    saving.value = false;
  }
}

async function updateFunction(member: ProjectMember, value: string) {
  if (!value || value === member.work_function) return;
  saving.value = true;
  try {
    await api(`/api/v1/projects/${props.projectId}/members/${member.id}/function`, {
      method: 'PATCH',
      body: JSON.stringify({ work_function: value }),
    });
    await loadMembers();
    showToast('成员职责已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新成员职责失败', 'error');
  } finally {
    saving.value = false;
  }
}

async function removeMember(memberId: string) {
  saving.value = true;
  try {
    await api(`/api/v1/projects/${props.projectId}/members/${memberId}`, { method: 'DELETE' });
    pendingRemoveId.value = '';
    await loadMembers();
    showToast('成员已从项目移除', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '移除项目成员失败', 'error');
  } finally {
    saving.value = false;
  }
}

onMounted(loadMembers);
</script>

<template>
  <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
    <header class="px-5 py-4 border-b border-light-outline-variant flex flex-wrap items-center justify-between gap-2">
      <div>
        <h2 class="text-[15px] font-semibold text-light-on-surface">项目成员与角色</h2>
        <p class="text-[12px] text-light-on-surface-variant mt-0.5">平台账号先创建，再加入当前项目并分配项目角色与职责。</p>
      </div>
      <span class="text-[12px] text-light-on-surface-variant tabular-nums">{{ appState.projectMembers.length }} 位成员</span>
    </header>

    <div class="p-5 space-y-4">
      <p class="text-[12px] text-light-on-surface-variant">工作职责仅用于人员身份说明，不改变项目角色、任务分派或审核权限。</p>
      <div v-if="error" role="alert" class="rounded border border-light-error/30 bg-light-error-container text-light-on-error-container px-3 py-2 text-[12px]">
        {{ error }}
      </div>

      <div class="rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 p-4 space-y-3">
        <h3 class="text-[13px] font-semibold text-light-on-surface">添加已有平台账号</h3>
        <div v-if="!availableCandidates.length && !loading" class="text-[12px] text-light-on-surface-variant">
          当前租户没有可添加的账号。平台管理员可先到“用户与租户”创建成员账号。
        </div>
        <div v-else class="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-4 gap-3">
          <label class="text-[12px] text-light-on-surface-variant space-y-1">
            <span class="block">成员账号</span>
            <select v-model="selectedMemberId" class="w-full h-9 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface" :disabled="loading || saving">
              <option v-for="item in availableCandidates" :key="item.id" :value="item.id">{{ item.name }}（{{ item.username }}）</option>
            </select>
          </label>
          <label class="text-[12px] text-light-on-surface-variant space-y-1">
            <span class="block">项目角色</span>
            <select v-model="role" class="w-full h-9 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface" :disabled="saving">
              <option v-for="item in roleOptions" :key="item.value" :value="item.value">{{ item.label }}</option>
            </select>
          </label>
          <label class="text-[12px] text-light-on-surface-variant space-y-1">
            <span class="block">工作职责</span>
            <select v-model="workFunction" class="w-full h-9 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-light-on-surface" :disabled="saving">
              <option value="product">产品</option>
              <option value="architect">架构</option>
              <option value="developer">研发</option>
              <option value="tester">测试</option>
              <option value="other">其他</option>
            </select>
          </label>
          <label v-if="role === 'manager'" class="text-[12px] text-light-on-surface-variant">
            <span class="block">任命原因</span>
            <input v-model="grantReason" maxlength="1000" required class="w-full h-9 px-2 rounded border border-light-outline-variant">
          </label>
          <div class="flex items-end">
            <button type="button" :disabled="loading || saving || !selectedMemberId || (role === 'manager' && !grantReason.trim())" class="w-full h-9 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium disabled:opacity-50" @click="addMember">
              {{ saving ? '处理中…' : '添加到项目' }}
            </button>
          </div>
        </div>
        <p class="text-[11px] text-light-on-surface-variant">Owner 角色仍仅由平台管理员按原权限处理。项目管理员可为新成员任命同级，需留原因；已有成员请使用「管理成员 → 修改角色」，不能在这里覆盖。</p>
      </div>

      <div v-if="loading && !appState.projectMembers.length" class="py-5 text-center text-[12px] text-light-on-surface-variant">正在加载项目成员…</div>
      <div v-else-if="!appState.projectMembers.length" class="py-5 text-center text-[12px] text-light-on-surface-variant">项目暂时没有成员记录。</div>
      <div v-else class="overflow-x-auto">
        <table class="w-full text-left text-[12px]">
          <thead class="text-light-on-surface-variant bg-light-surface-container-low">
            <tr>
              <th class="px-3 py-2 font-medium">成员</th>
              <th class="px-3 py-2 font-medium">项目角色</th>
              <th class="px-3 py-2 font-medium">工作职责</th>
              <th class="px-3 py-2 font-medium text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-light-outline-variant">
            <tr v-for="member in appState.projectMembers" :key="member.id">
              <td class="px-3 py-2.5">
                <div class="font-medium text-light-on-surface">{{ member.name }}</div>
                <div class="text-[11px] text-light-on-surface-variant">{{ member.username }} · {{ member.account_role }}</div>
              </td>
              <td class="px-3 py-2.5 text-light-on-surface">{{ member.project_role }}</td>
              <td class="px-3 py-2.5">
                <select :value="member.work_function" class="h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest" :disabled="saving" @change="updateFunction(member, ($event.target as HTMLSelectElement).value)">
                  <option value="product">产品</option>
                  <option value="architect">架构</option>
                  <option value="developer">研发</option>
                  <option value="tester">测试</option>
                  <option value="other">其他</option>
                </select>
              </td>
              <td class="px-3 py-2.5 text-right">
                <template v-if="pendingRemoveId === member.id">
                  <button type="button" class="text-light-error font-medium mr-2" :disabled="saving" @click="removeMember(member.id)">确认移除</button>
                  <button type="button" class="text-light-on-surface-variant" :disabled="saving" @click="pendingRemoveId = ''">取消</button>
                </template>
                <button v-else-if="!['manager', 'owner'].includes(member.project_role) || isAdmin || currentProjectRole === 'owner'"
                  type="button" class="text-light-error font-medium" :disabled="saving || member.project_role === 'owner' && appState.projectMembers.filter(item => item.project_role === 'owner').length <= 1" @click="pendingRemoveId = member.id">
                  移除
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </section>
</template>
