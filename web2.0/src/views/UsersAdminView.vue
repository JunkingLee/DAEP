<script setup lang="ts">
import { computed } from 'vue';
import { formatTime } from '../api';
import StatusTag from '../components/StatusTag.vue';
import { appState, isAdmin } from '../store/appStore';

const tenantNameMap = computed(() => {
  const m = new Map<string, string>();
  for (const t of appState.tenants) {
    m.set(t.id, t.name);
  }
  return m;
});

const filteredTenants = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.tenants;
  return appState.tenants.filter(
    (t) => t.name.toLowerCase().includes(q) || t.id.toLowerCase().includes(q)
  );
});

const filteredUsers = computed(() => {
  const q = appState.searchQuery.trim().toLowerCase();
  if (!q) return appState.users;
  return appState.users.filter(
    (u) =>
      u.name.toLowerCase().includes(q) ||
      (u.username || '').toLowerCase().includes(q) ||
      u.role.toLowerCase().includes(q) ||
      u.id.toLowerCase().includes(q) ||
      (tenantNameMap.value.get(u.tenant_id) || '').toLowerCase().includes(q)
  );
});

function accountRoleLabel(role: string) {
  if (role === 'admin') return '系统管理员';
  if (role === 'manager') return '平台经理';
  return '普通成员';
}
</script>

<template>
  <div v-if="!isAdmin" class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg p-8 text-center">
    <span class="material-symbols-outlined text-[32px] text-light-error" aria-hidden="true">lock</span>
    <h2 class="text-[16px] font-semibold text-light-on-surface mt-2">需要平台管理员权限</h2>
    <p class="text-[13px] text-light-on-surface-variant mt-1">仅系统管理员可管理多租户 Tenant 与平台成员账号。</p>
  </div>

  <div v-else class="space-y-6">
    <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
      <div>
        <h1 class="text-[20px] leading-[28px] font-semibold tracking-tight text-light-on-surface">
          用户与租户管理
        </h1>
        <p class="text-[13px] text-light-on-surface-variant mt-0.5">
          管理平台 Tenant 隔离域、人类成员账号、密码策略与个人访问 Token 生命周期
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-2">
        <button
          type="button"
          class="inline-flex items-center gap-1.5 h-9 px-3 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[13px] font-medium hover:bg-light-surface-container-low"
          @click="appState.modals.createTenant = true"
        >
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">domain_add</span>
          <span>新建 Tenant</span>
        </button>
        <button
          type="button"
          class="inline-flex items-center gap-1.5 h-9 px-3.5 rounded bg-light-primary text-light-on-primary text-[13px] font-medium hover:bg-light-primary-container"
          @click="appState.modals.createUser = true"
        >
          <span class="material-symbols-outlined text-[16px]" aria-hidden="true">person_add</span>
          <span>创建平台用户</span>
        </button>
      </div>
    </div>

    <!-- Tenants Strip -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
      <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between">
        <h2 class="text-[15px] font-semibold text-light-on-surface">租户空间 (Tenants)</h2>
        <span class="text-[12px] text-light-on-surface-variant font-mono tabular-nums">{{ filteredTenants.length }} 个租户</span>
      </header>
      <div v-if="!filteredTenants.length" class="p-6 text-center text-[13px] text-light-on-surface-variant">
        没有匹配的租户记录
      </div>
      <div v-else class="p-4 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-3">
        <div
          v-for="t in filteredTenants"
          :key="t.id"
          class="p-3.5 rounded border border-light-outline-variant bg-light-surface-container-low/40 flex items-start justify-between gap-2"
        >
          <div class="min-w-0">
            <p class="text-[14px] font-semibold text-light-on-surface truncate">{{ t.name }}</p>
            <p class="text-[12px] font-mono text-light-on-surface-variant truncate mt-0.5">{{ t.id }}</p>
            <p class="text-[11px] font-mono tabular-nums text-light-on-surface-variant mt-1">
              创建于 {{ formatTime(t.created_at) }}
            </p>
          </div>
          <StatusTag :label="t.status" :tone="t.status === 'ACTIVE' ? 'success' : 'neutral'" />
        </div>
      </div>
    </section>

    <!-- Users Table -->
    <section class="bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden">
      <header class="px-5 py-3.5 border-b border-light-outline-variant flex items-center justify-between gap-3">
        <h2 class="text-[15px] font-semibold text-light-on-surface">平台成员列表 ({{ filteredUsers.length }})</h2>
      </header>
      <div v-if="!filteredUsers.length" class="p-8 text-center text-[13px] text-light-on-surface-variant">
        没有匹配的平台成员账号
      </div>
      <div v-else class="overflow-x-auto focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-light-primary"
        role="region" aria-label="平台成员表格" tabindex="0">
        <table class="w-full text-left border-collapse text-[13px]">
          <thead class="whitespace-nowrap">
            <tr class="border-b border-light-outline-variant bg-light-surface-container-low text-[12px] text-light-on-surface-variant">
              <th class="py-2.5 px-4 font-medium">成员姓名</th>
              <th class="py-2.5 px-4 font-medium">用户名</th>
              <th class="py-2.5 px-4 font-medium">平台角色</th>
              <th class="py-2.5 px-4 font-medium">所属租户</th>
              <th class="py-2.5 px-4 font-medium">账号状态</th>
              <th class="py-2.5 px-4 font-medium">Token 状态</th>
              <th class="py-2.5 px-4 font-medium">创建时间</th>
              <th class="py-2.5 px-4 font-medium text-right">操作</th>
            </tr>
          </thead>
          <tbody class="divide-y divide-light-outline-variant">
            <tr v-for="u in filteredUsers" :key="u.id" class="hover:bg-light-surface-container-low/40">
              <td class="py-3 px-4 min-w-[10rem] max-w-[22rem] font-medium text-light-on-surface [overflow-wrap:anywhere]">{{ u.name }}</td>
              <td class="py-3 px-4 min-w-[10rem] max-w-[22rem] font-mono text-[12px] text-light-on-surface-variant [overflow-wrap:anywhere]">{{ u.username }}</td>
              <td class="py-3 px-4">
                <StatusTag
                  :label="accountRoleLabel(u.role)"
                  :tone="u.role === 'admin' ? 'secondary' : u.role === 'manager' ? 'primary' : 'neutral'"
                />
              </td>
              <td class="py-3 px-4 min-w-[8rem] max-w-[18rem] text-light-on-surface-variant [overflow-wrap:anywhere]">
                {{ tenantNameMap.get(u.tenant_id) || u.tenant_id }}
              </td>
              <td class="py-3 px-4">
                <StatusTag
                  :label="u.password_status === 'ACTIVE' ? '已启用' : '已停用'"
                  :tone="u.password_status === 'ACTIVE' ? 'success' : 'error'"
                />
              </td>
              <td class="py-3 px-4">
                <StatusTag
                  :label="u.token_status === 'ACTIVE' ? '有效' : '已吊销'"
                  :tone="u.token_status === 'ACTIVE' ? 'primary' : 'neutral'"
                />
              </td>
              <td class="py-3 px-4 font-mono tabular-nums text-[12px] text-light-on-surface-variant whitespace-nowrap">
                {{ formatTime(u.created_at) }}
              </td>
              <td class="py-3 px-4 text-right whitespace-nowrap">
                <button
                  type="button"
                  class="h-8 shrink-0 whitespace-nowrap px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[12px] font-medium hover:bg-light-surface-container-low"
                  @click="appState.modals.userDetailId = u.id"
                >
                  详情与管理
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
