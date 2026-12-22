<script setup lang="ts">
import { ref } from 'vue';
import { ApiError } from '../api';
import { appState, login } from '../store/appStore';

const username = ref('');
const password = ref('');
const showPassword = ref(false);
const submitting = ref(false);

async function handleSubmit() {
  if (!username.value.trim() || !password.value) {
    appState.authError = '请输入账号和密码';
    return;
  }
  if (submitting.value) return;
  submitting.value = true;
  try {
    await login(username.value, password.value);
    password.value = '';
  } catch (e) {
    if (!appState.me && !appState.token && !(e instanceof ApiError && e.status === 499)) {
      appState.authError = e instanceof Error ? e.message : '登录失败';
    }
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <main class="welcome">
    <section>
      <img src="/logo/daep-mark.svg" alt="" width="56" height="56" />
      <h1>登录 DAEP</h1>
      <p>进入你的项目工作空间</p>
        <form class="flex flex-col gap-4" @submit.prevent="handleSubmit">
          <div class="flex flex-col gap-1.5">
            <label for="login-username" class="text-[13px] font-medium text-light-on-surface">账号</label>
            <input
              id="login-username"
              v-model="username"
              type="text"
              autocomplete="username"
              placeholder="请输入账号（例如 admin）"
              class="w-full rounded bg-light-surface-container-lowest border border-light-outline-variant px-3.5 py-2.5 text-[14px] text-light-on-surface focus:border-light-primary focus:outline-none focus:ring-2 focus:ring-light-primary/20"
            />
          </div>

          <div class="flex flex-col gap-1.5">
            <label for="login-password" class="text-[13px] font-medium text-light-on-surface">密码</label>
            <div class="relative">
              <input
                id="login-password"
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                autocomplete="current-password"
                placeholder="请输入密码"
                class="w-full rounded bg-light-surface-container-lowest border border-light-outline-variant pl-3.5 pr-10 py-2.5 text-[14px] text-light-on-surface focus:border-light-primary focus:outline-none focus:ring-2 focus:ring-light-primary/20"
              />
              <button
                type="button"
                aria-label="切换密码显示"
                class="absolute right-2.5 top-1/2 -translate-y-1/2 text-light-on-surface-variant hover:text-light-on-surface p-1"
                @click="showPassword = !showPassword"
              >
                <span class="material-symbols-outlined text-[18px]" aria-hidden="true">{{
                  showPassword ? 'visibility_off' : 'visibility'
                }}</span>
              </button>
            </div>
          </div>

          <div
            v-if="appState.authError"
            role="alert"
            class="px-3.5 py-2.5 rounded bg-light-error-container text-light-on-error-container text-[13px] flex items-center gap-2"
          >
            <span class="material-symbols-outlined text-[16px]" aria-hidden="true">error</span>
            <span>{{ appState.authError }}<small class="block mt-1">请使用账户密码登录。API / MCP 使用独立 Token。</small></span>
          </div>

          <button
            type="submit"
            :disabled="submitting"
            class="mt-2 w-full inline-flex items-center justify-center gap-2 px-4 py-2.5 rounded bg-light-primary text-light-on-primary hover:bg-light-primary-container disabled:opacity-60 transition-colors duration-100 text-[13px] font-medium whitespace-nowrap shrink-0"
          >
            <span class="material-symbols-outlined text-[18px]" aria-hidden="true">login</span>
            <span>{{ submitting ? '正在验证登录…' : '登录并进入平台' }}</span>
          </button>
        </form>

    </section>
  </main>
</template>
