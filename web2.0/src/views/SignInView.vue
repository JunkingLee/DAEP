<script setup lang="ts">
import { ref } from 'vue';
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
  submitting.value = true;
  try {
    await login(username.value, password.value);
    password.value = '';
  } catch (e) {
    appState.authError = e instanceof Error ? e.message : '登录失败';
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <main class="min-h-screen flex items-center justify-center p-6 bg-light-surface">
    <section class="w-full max-w-[960px] bg-light-surface-container-lowest border border-light-outline-variant rounded-lg overflow-hidden grid grid-cols-1 lg:grid-cols-12">
      <div class="lg:col-span-5 bg-light-primary text-light-on-primary p-8 lg:p-10 flex flex-col justify-between gap-8">
        <div class="flex flex-col gap-6">
          <div class="flex items-center justify-between">
            <div class="w-11 h-11 rounded-lg bg-light-surface-container-lowest text-light-primary flex items-center justify-center">
              <span class="material-symbols-outlined text-[24px]" aria-hidden="true">hub</span>
            </div>
            <span class="font-mono text-[12px] text-light-on-primary-container">1.0.0-rc9</span>
          </div>
          <div class="flex flex-col gap-2">
            <h1 class="text-[36px] leading-[44px] font-semibold tracking-tight text-light-on-primary">DAEP</h1>
            <p class="text-[15px] leading-[22px] font-medium text-light-on-primary-container">
              Distributed Agentic Engineering Platform
            </p>
            <p class="text-[14px] leading-[22px] text-light-on-primary-container/90 pt-2">
              Build Together · Deliver Better
            </p>
          </div>
          <p class="text-[12px] text-light-on-primary-container/90 pt-2 border-t border-light-on-primary/15">
            AI-Powered · Role-Based · Governance-Driven
          </p>
        </div>
        <p class="text-[12px] text-light-on-primary-container/80">
          以任务为中心的分布式智能体工程控制平面
        </p>
      </div>

      <div class="lg:col-span-7 bg-light-surface-container-lowest p-8 lg:p-10 flex flex-col justify-center gap-6">
        <header class="flex flex-col gap-1.5">
          <h2 class="text-[24px] leading-[32px] font-semibold text-light-on-surface">欢迎进入 DAEP</h2>
          <p class="text-[14px] leading-[22px] text-light-on-surface-variant">
            使用 DAEP 账号登录，进入你的项目工作台。
          </p>
        </header>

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
            <span>{{ appState.authError }}</span>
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

        <footer class="pt-4 border-t border-light-outline-variant">
          <p class="text-[13px] text-light-on-surface-variant">
            账号由系统管理员创建。API / MCP 使用独立 Token，不作为 Web 登录方式。
          </p>
        </footer>
      </div>
    </section>
  </main>
</template>
