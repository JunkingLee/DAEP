<script setup lang="ts">
import { reactive, ref, watch } from 'vue';
import { formatTime, projectRoleLabel, workFunctionLabel } from '../../api';
import ModalShell from '../ModalShell.vue';
import StatusTag from '../StatusTag.vue';
import {
  api,
  appState,
  AUTH_STORAGE_KEY,
  loadInbox,
  loadTenants,
  loadUsers,
  showToast,
} from '../../store/appStore';
import type { PlatformMember } from '../../types';

const busy = ref(false);

// 1. Profile & Change Password Modal (daep_6)
const profileForm = reactive({ name: '', username: '' });
const pwForm = reactive({ current_password: '', new_password: '', confirm_password: '' });
watch(
  () => appState.modals.profile,
  (open) => {
    if (open && appState.me) {
      profileForm.name = appState.me.name;
      profileForm.username = appState.me.username || '';
      pwForm.current_password = '';
      pwForm.new_password = '';
      pwForm.confirm_password = '';
    }
  }
);
async function saveProfile() {
  if (!profileForm.name.trim() || !profileForm.username.trim()) return;
  busy.value = true;
  try {
    const updated = await api<{ id: string; name: string; username: string; role: string }>('/api/v1/me', {
      method: 'PATCH',
      body: JSON.stringify(profileForm),
    });
    appState.me = updated;
    showToast('个人资料已更新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '更新资料失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function changePassword() {
  if (pwForm.new_password.length < 12) {
    showToast('新密码长度至少需 12 位', 'error');
    return;
  }
  if (pwForm.new_password !== pwForm.confirm_password) {
    showToast('两次输入的新密码不一致', 'error');
    return;
  }
  busy.value = true;
  try {
    const res = await api<{ access_token: string }>('/api/v1/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({
        current_password: pwForm.current_password,
        new_password: pwForm.new_password,
      }),
    });
    appState.token = res.access_token;
    localStorage.setItem(AUTH_STORAGE_KEY, res.access_token);
    pwForm.current_password = '';
    pwForm.new_password = '';
    pwForm.confirm_password = '';
    showToast('密码已更新，登录凭证已自动刷新', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '修改密码失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 2. Create User Modal
const userForm = reactive({
  name: '',
  username: '',
  password: '',
  role: 'member',
  tenant_id: 'tenant-default',
});
const createdUserToken = ref('');
watch(
  () => appState.modals.createUser,
  (open) => {
    if (open) {
      userForm.name = '';
      userForm.username = '';
      userForm.password = '';
      userForm.role = 'member';
      userForm.tenant_id = appState.tenants[0]?.id || 'tenant-default';
      createdUserToken.value = '';
    }
  }
);
async function submitCreateUser() {
  if (!userForm.name.trim()) return;
  if (userForm.password.length < 12) {
    showToast('密码长度需在 12-256 位之间', 'error');
    return;
  }
  busy.value = true;
  try {
    const res = await api<{ token: string }>('/api/v1/members', {
      method: 'POST',
      body: JSON.stringify({
        name: userForm.name.trim(),
        username: userForm.username.trim() || undefined,
        password: userForm.password || undefined,
        role: userForm.role,
        tenant_id: userForm.tenant_id,
      }),
    });
    createdUserToken.value = res.token;
    await loadUsers();
    showToast('平台用户创建成功', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建用户失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 3. User Detail & Lifecycle Modal
const userDetail = ref<PlatformMember | null>(null);
const resetPw = ref('');
const rotatedUserToken = ref('');

async function loadUserDetail(mid: string) {
  rotatedUserToken.value = '';
  resetPw.value = '';
  try {
    userDetail.value = await api<PlatformMember>(`/api/v1/members/${mid}`);
  } catch (err) {
    showToast(err instanceof Error ? err.message : '加载用户详情失败', 'error');
  }
}
watch(
  () => appState.modals.userDetailId,
  (mid) => {
    if (mid) loadUserDetail(mid);
    else userDetail.value = null;
  }
);
async function toggleAccountStatus(enable: boolean) {
  const mid = appState.modals.userDetailId;
  if (!mid) return;
  busy.value = true;
  try {
    await api(`/api/v1/members/${mid}/${enable ? 'enable' : 'disable'}`, { method: 'POST', body: '{}' });
    await Promise.all([loadUserDetail(mid), loadUsers()]);
    showToast(enable ? '账号已启用' : '账号已停用并联动回收名下 Agent', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '操作失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function submitResetPassword() {
  const mid = appState.modals.userDetailId;
  if (!mid || resetPw.value.length < 12) {
    showToast('新密码长度至少 12 位', 'error');
    return;
  }
  busy.value = true;
  try {
    await api(`/api/v1/members/${mid}/reset-password`, {
      method: 'POST',
      body: JSON.stringify({ password: resetPw.value }),
    });
    resetPw.value = '';
    await Promise.all([loadUserDetail(mid), loadUsers()]);
    showToast('密码已重置（旧 Token 已失效）', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '重置失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function rotateUserToken() {
  const mid = appState.modals.userDetailId;
  if (!mid) return;
  busy.value = true;
  try {
    const res = await api<{ token: string }>(`/api/v1/members/${mid}/rotate-token`, { method: 'POST', body: '{}' });
    rotatedUserToken.value = res.token;
    await Promise.all([loadUserDetail(mid), loadUsers()]);
    showToast('已轮换并签发新成员 Token', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '轮换失败', 'error');
  } finally {
    busy.value = false;
  }
}
async function revokeUserToken() {
  const mid = appState.modals.userDetailId;
  if (!mid) return;
  busy.value = true;
  try {
    await api(`/api/v1/members/${mid}/revoke-token`, { method: 'POST', body: '{}' });
    rotatedUserToken.value = '';
    await Promise.all([loadUserDetail(mid), loadUsers()]);
    showToast('成员访问 Token 已吊销', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '吊销失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 4. Create Tenant Modal
const tenantName = ref('');
watch(
  () => appState.modals.createTenant,
  (open) => {
    if (open) tenantName.value = '';
  }
);
async function submitCreateTenant() {
  if (!tenantName.value.trim()) return;
  busy.value = true;
  try {
    await api('/api/v1/tenants', {
      method: 'POST',
      body: JSON.stringify({ name: tenantName.value.trim() }),
    });
    appState.modals.createTenant = false;
    await loadTenants();
    showToast('新租户已创建', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '创建租户失败', 'error');
  } finally {
    busy.value = false;
  }
}

// 5. Send Collaboration Message Modal
const msgForm = reactive({
  recipient_member_id: '',
  task_id: '',
  priority: 'NORMAL',
  title: '',
  content: '',
});
watch(
  () => appState.modals.sendMessage,
  (open) => {
    if (open) {
      msgForm.recipient_member_id =
        appState.projectMembers.find((m) => m.id !== appState.me?.id)?.id || appState.projectMembers[0]?.id || '';
      msgForm.task_id = appState.activeTaskId || '';
      msgForm.priority = 'NORMAL';
      msgForm.title = '';
      msgForm.content = '';
    }
  }
);
async function submitSendMessage() {
  if (!msgForm.recipient_member_id || !msgForm.title.trim() || !msgForm.content.trim()) return;
  busy.value = true;
  try {
    await api('/api/v1/messages', {
      method: 'POST',
      body: JSON.stringify({
        recipient_member_id: msgForm.recipient_member_id,
        project_id: appState.selectedProjectId || undefined,
        task_id: msgForm.task_id || undefined,
        priority: msgForm.priority,
        title: msgForm.title.trim(),
        content: msgForm.content.trim(),
      }),
    });
    appState.modals.sendMessage = false;
    await loadInbox();
    showToast('协作消息已发送至目标成员收件箱', 'success');
  } catch (err) {
    showToast(err instanceof Error ? err.message : '发送失败', 'error');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <!-- 1. Profile & Password (daep_6) -->
  <ModalShell
    :open="appState.modals.profile"
    title="个人资料与账号安全"
    subtitle="修改显示名称、登录用户名及个人账号密码"
    max-width-class="max-w-lg"
    @close="appState.modals.profile = false"
  >
    <div class="space-y-6">
      <form class="space-y-3" @submit.prevent="saveProfile">
        <h3 class="text-[14px] font-semibold">基础信息</h3>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label class="block text-[12px] font-medium mb-1">显示姓名</label>
            <input v-model="profileForm.name" type="text" required class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
          </div>
          <div>
            <label class="block text-[12px] font-medium mb-1">登录用户名</label>
            <input v-model="profileForm.username" type="text" required class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px] font-mono" />
          </div>
        </div>
        <div class="flex justify-end">
          <button type="submit" :disabled="busy" class="h-8 px-3.5 rounded bg-light-primary text-light-on-primary text-[12px] font-medium">
            保存资料
          </button>
        </div>
      </form>

      <form class="space-y-3 pt-4 border-t border-light-outline-variant" @submit.prevent="changePassword">
        <h3 class="text-[14px] font-semibold">修改登录密码</h3>
        <div>
          <label class="block text-[12px] font-medium mb-1">当前密码</label>
          <input v-model="pwForm.current_password" type="password" required class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
          <div>
            <label class="block text-[12px] font-medium mb-1">新密码（至少 12 位）</label>
            <input v-model="pwForm.new_password" type="password" required minlength="12" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
          </div>
          <div>
            <label class="block text-[12px] font-medium mb-1">确认新密码</label>
            <input v-model="pwForm.confirm_password" type="password" required minlength="12" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
          </div>
        </div>
        <div class="flex justify-end">
          <button type="submit" :disabled="busy" class="h-8 px-3.5 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low">
            确认修改密码
          </button>
        </div>
      </form>
    </div>
  </ModalShell>

  <!-- 2. Create User -->
  <ModalShell
    :open="appState.modals.createUser"
    title="创建平台成员账号"
    subtitle="新建人类账号并绑定至指定 Tenant（系统管理员可通过账号详情管理生命周期）"
    max-width-class="max-w-lg"
    @close="appState.modals.createUser = false"
  >
    <div v-if="createdUserToken" class="space-y-4">
      <div class="p-3.5 rounded border border-success/30 bg-success-container text-on-success-container text-[13px]">
        用户已创建成功！以下为一次性个人 API 访问 Token（关闭后不可再次查看）：
      </div>
      <pre class="p-3 rounded border border-light-outline-variant bg-light-surface-container-low font-mono text-[12px] break-all whitespace-pre-wrap">{{ createdUserToken }}</pre>
      <div class="flex justify-end">
        <button type="button" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium" @click="appState.modals.createUser = false">
          完成
        </button>
      </div>
    </div>

    <form v-else class="space-y-4" @submit.prevent="submitCreateUser">
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">成员姓名 *</label>
          <input v-model="userForm.name" type="text" required placeholder="例如：张明" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">用户名（可选，默认自动生成）</label>
          <input v-model="userForm.username" type="text" placeholder="zhang.ming" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px] font-mono" />
        </div>
      </div>
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">平台账号角色</label>
          <select v-model="userForm.role" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="member">普通成员 (member)</option>
            <option value="manager">平台经理 (manager)</option>
          </select>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">所属租户 (Tenant)</label>
          <select v-model="userForm.tenant_id" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option v-for="t in appState.tenants" :key="t.id" :value="t.id">{{ t.name }}</option>
          </select>
        </div>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">初始密码（必填，12-256 位）</label>
        <input v-model="userForm.password" type="password" required minlength="12" maxlength="256" autocomplete="new-password" placeholder="设置该成员的 Web 登录密码（至少 12 位）" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createUser = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !userForm.name.trim() || userForm.password.length < 12" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          {{ busy ? '创建中…' : '创建用户' }}
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 3. User Detail & Lifecycle -->
  <ModalShell
    :open="Boolean(appState.modals.userDetailId)"
    :title="userDetail?.name || '成员账号详情'"
    :subtitle="userDetail ? `@${userDetail.username} · 创建于 ${formatTime(userDetail.created_at)}` : '加载中…'"
    max-width-class="max-w-2xl"
    @close="appState.modals.userDetailId = null"
  >
    <div v-if="userDetail" class="space-y-5">
      <div class="p-4 rounded-lg border border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-3">
        <div class="flex flex-wrap items-center gap-2">
          <StatusTag
            :label="userDetail.password_status === 'ACTIVE' ? '账号已启用' : '账号已停用'"
            :tone="userDetail.password_status === 'ACTIVE' ? 'success' : 'error'"
          />
          <StatusTag
            :label="`Token: ${userDetail.token_status}`"
            :tone="userDetail.token_status === 'ACTIVE' ? 'primary' : 'neutral'"
          />
        </div>
        <div v-if="userDetail.id !== appState.me?.id" class="flex items-center gap-2">
          <button
            v-if="userDetail.password_status === 'ACTIVE'"
            type="button"
            :disabled="busy"
            class="h-8 px-3 rounded bg-light-error-container text-light-on-error-container border border-light-error/20 text-[12px] font-medium"
            @click="toggleAccountStatus(false)"
          >
            停用账号
          </button>
          <button
            v-else
            type="button"
            :disabled="busy"
            class="h-8 px-3 rounded bg-success text-on-success text-[12px] font-medium"
            @click="toggleAccountStatus(true)"
          >
            重新启用
          </button>
        </div>
      </div>

      <!-- Password Reset & Token Controls -->
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-4">
        <section class="p-4 rounded-lg border border-light-outline-variant space-y-2.5">
          <h3 class="text-[13px] font-semibold">管理员重置密码</h3>
          <input v-model="resetPw" type="password" placeholder="输入新密码（至少 12 位）…" class="w-full h-8 px-2.5 rounded border border-light-outline-variant text-[12px]" />
          <button type="button" :disabled="busy || resetPw.length < 12" class="h-8 px-3 rounded border border-light-outline-variant text-[12px] font-medium hover:bg-light-surface-container-low disabled:opacity-50" @click="submitResetPassword">
            执行重置密码
          </button>
        </section>

        <section class="p-4 rounded-lg border border-light-outline-variant space-y-2.5">
          <h3 class="text-[13px] font-semibold">个人访问 Token 控制</h3>
          <div class="flex items-center gap-2">
            <button type="button" :disabled="busy" class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-[12px] font-medium" @click="rotateUserToken">
              轮换签发新 Token
            </button>
            <button type="button" :disabled="busy" class="h-8 px-3 rounded border border-light-outline-variant text-[12px] font-medium" @click="revokeUserToken">
              吊销 Token
            </button>
          </div>
          <pre v-if="rotatedUserToken" class="p-2 rounded border border-light-outline-variant bg-light-surface-container-low font-mono text-[11px] break-all whitespace-pre-wrap">{{ rotatedUserToken }}</pre>
        </section>
      </div>

      <!-- Joined Projects -->
      <section class="space-y-2">
        <h3 class="text-[14px] font-semibold">参与的项目 ({{ userDetail.projects?.length || 0 }})</h3>
        <div v-if="!userDetail.projects?.length" class="text-[12px] text-light-on-surface-variant">尚未加入任何项目。</div>
        <ul v-else class="divide-y divide-light-outline-variant border border-light-outline-variant rounded-lg">
          <li v-for="p in userDetail.projects" :key="p.id" class="px-4 py-2.5 flex items-center justify-between text-[13px]">
            <span class="font-medium">{{ p.name }}</span>
            <span class="text-[12px] text-light-on-surface-variant">
              {{ projectRoleLabel(p.project_role) }} · {{ workFunctionLabel(p.work_function) }}
            </span>
          </li>
        </ul>
      </section>
    </div>
  </ModalShell>

  <!-- 4. Create Tenant -->
  <ModalShell
    :open="appState.modals.createTenant"
    title="新建租户隔离空间 (Tenant)"
    subtitle="创建独立的数据、项目与成员隔离租户"
    max-width-class="max-w-md"
    @close="appState.modals.createTenant = false"
  >
    <form class="space-y-4" @submit.prevent="submitCreateTenant">
      <div>
        <label class="block text-[12px] font-medium mb-1">租户名称 *</label>
        <input v-model="tenantName" type="text" required placeholder="例如：核心基础设施团队" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.createTenant = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !tenantName.trim()" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          创建 Tenant
        </button>
      </div>
    </form>
  </ModalShell>

  <!-- 5. Send Collaboration Message -->
  <ModalShell
    :open="appState.modals.sendMessage"
    title="发送站内协作消息"
    subtitle="向项目成员推送高优先级协作提醒或任务异常协调请求"
    max-width-class="max-w-lg"
    @close="appState.modals.sendMessage = false"
  >
    <form class="space-y-4" @submit.prevent="submitSendMessage">
      <div class="grid grid-cols-1 sm:grid-cols-2 gap-3">
        <div>
          <label class="block text-[12px] font-medium mb-1">接收成员 *</label>
          <select v-model="msgForm.recipient_member_id" required class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option v-for="m in appState.projectMembers" :key="m.id" :value="m.id">{{ m.name }}</option>
          </select>
        </div>
        <div>
          <label class="block text-[12px] font-medium mb-1">优先级</label>
          <select v-model="msgForm.priority" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
            <option value="LOW">LOW</option>
            <option value="NORMAL">NORMAL</option>
            <option value="HIGH">HIGH</option>
            <option value="URGENT">URGENT</option>
          </select>
        </div>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">关联任务（可选）</label>
        <select v-model="msgForm.task_id" class="w-full h-9 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px]">
          <option value="">无特定关联任务</option>
          <option v-for="t in appState.tasks" :key="t.id" :value="t.id">{{ t.title }}</option>
        </select>
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">消息标题 *</label>
        <input v-model="msgForm.title" type="text" required placeholder="例如：请协助审核接口变更交付物" class="w-full h-9 px-3 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div>
        <label class="block text-[12px] font-medium mb-1">正文内容 *</label>
        <textarea v-model="msgForm.content" rows="3" required class="w-full px-3 py-2 rounded border border-light-outline-variant text-[13px]" />
      </div>
      <div class="flex justify-end gap-2 pt-2">
        <button type="button" class="h-9 px-4 rounded border border-light-outline-variant text-[13px]" @click="appState.modals.sendMessage = false">
          取消
        </button>
        <button type="submit" :disabled="busy || !msgForm.recipient_member_id || !msgForm.title.trim() || !msgForm.content.trim()" class="h-9 px-4 rounded bg-light-primary text-light-on-primary text-[13px] font-medium disabled:opacity-50">
          发送消息
        </button>
      </div>
    </form>
  </ModalShell>
</template>
