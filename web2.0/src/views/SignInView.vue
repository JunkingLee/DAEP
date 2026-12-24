<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { ApiError } from '../api';
import { appState, login } from '../store/appStore';

const username = ref('');
const password = ref('');
const showPassword = ref(false);
const submitting = ref(false);

const enabled = ref(false);
const registering = ref(false);
const saving = ref(false);
const registrationNotice = ref('');
const registrationError = ref('');
const displayName = ref('');
const newUsername = ref('');
const newPassword = ref('');
const configAbort = new AbortController();
let alive = true;

onMounted(async () => {
  const timer = setTimeout(() => configAbort.abort(), 5000);
  try {
    const response = await fetch('/api/v1/auth/registration-config', {
      credentials: 'omit', redirect: 'error', cache: 'no-store', signal: configAbort.signal,
    });
    const config = response.ok ? await response.json() : null;
    if (alive) enabled.value = config?.enabled === true;
  } catch { /* Old servers and unavailable configuration keep sign-in usable. */ }
  finally { clearTimeout(timer); }
});
onBeforeUnmount(() => { alive = false; configAbort.abort(); });

function registrationMode(open: boolean) {
  if (saving.value || submitting.value || (open && !enabled.value)) return;
  registering.value = open;
  showPassword.value = false;
  password.value = ''; newPassword.value = ''; displayName.value = ''; newUsername.value = '';
  registrationError.value = ''; registrationNotice.value = ''; appState.authError = '';
  nextTick(() => document.getElementById(open ? 'reg-name' : 'login-username')?.focus());
}

async function registerAccount() {
  if (!enabled.value || !registering.value || saving.value) return;
  const name = displayName.value.trim(), account = newUsername.value.trim().toLowerCase(), secret = newPassword.value;
  if (!name || [...name].length > 120 || /[\x00-\x1f\x7f]/.test(name) || !/^[a-z0-9][a-z0-9._-]{1,119}$/.test(account) ||
      [...secret].length < 12 || [...secret].length > 256 || secret.includes('\0')) {
    registrationError.value = '请核对姓名、账号格式和密码长度。'; return;
  }
  saving.value = true; registrationError.value = '';
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 12000);
  try {
    const response = await fetch('/api/v1/auth/register', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, credentials: 'omit', cache: 'no-store',
      redirect: 'error', signal: ctl.signal, body: JSON.stringify({name, username: account, password: secret}),
    });
    if (!alive) return;
    if (response.status !== 201) {
      if (response.status === 403) {
        enabled.value = false; registering.value = false; newPassword.value = ''; displayName.value = ''; newUsername.value = '';
        registrationNotice.value = '当前网络或服务未开放注册，请使用已有账号登录。';
        nextTick(() => document.getElementById('login-username')?.focus());
      } else registrationError.value = response.status === 429 ? '注册请求过于频繁，请稍后再试。' :
        response.status === 422 ? '注册信息格式不正确，请核对后再试。' :
        response.status === 409 ? '无法使用此账号注册，请更换账号或返回登录。' :
        '注册暂不可用，请稍后再试。';
      return;
    }
    const result = await response.json();
    if (!alive) return;
    if (result?.registered !== true || result.username !== account) throw Error('unexpected response');
    username.value = account; password.value = ''; newPassword.value = ''; displayName.value = ''; newUsername.value = '';
    registering.value = false; registrationNotice.value = '注册成功。请使用新账号和密码登录。';
    nextTick(() => document.getElementById('login-password')?.focus());
  } catch {
    if (alive) registrationError.value = '未能确认注册结果。请先尝试登录，再决定是否重新注册。';
  } finally { clearTimeout(timer); if (alive) saving.value = false; }
}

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
      <h1>{{ registering ? '注册 DAEP 账号' : '登录 DAEP' }}</h1>
      <p>{{ registering ? '注册后，请使用新账号登录。项目访问由项目管理员分配。' : '进入你的项目工作空间' }}</p>
      <p v-if="registrationNotice" role="status">{{ registrationNotice }}</p>
      <form v-if="registering" class="flex flex-col gap-3 text-left" @submit.prevent="registerAccount">
        <label for="reg-name">姓名</label>
        <input id="reg-name" v-model="displayName" required autocomplete="name" aria-describedby="reg-name-hint" class="reg-input" :disabled="saving" />
        <small id="reg-name-hint">1 至 120 个字符。</small>
        <label for="reg-account">新账号</label>
        <input id="reg-account" v-model="newUsername" required autocomplete="username" autocapitalize="none" spellcheck="false" aria-describedby="reg-account-hint" class="reg-input" :disabled="saving" />
        <small id="reg-account-hint">2 至 120 位，以英文字母或数字开头，可使用点、下划线和连字符。字母统一转为小写。</small>
        <label for="reg-password">新密码</label>
        <input id="reg-password" v-model="newPassword" type="password" required autocomplete="new-password" aria-describedby="reg-password-hint" class="reg-input" :disabled="saving" />
        <small id="reg-password-hint">12 至 256 个字符。</small>
        <p v-if="registrationError" role="alert" class="text-light-error">{{ registrationError }}</p>
        <button type="submit" :disabled="saving" class="w-full rounded bg-light-primary px-4 py-2.5 text-light-on-primary disabled:opacity-60">{{ saving ? '正在注册…' : '创建账号' }}</button>
        <button type="button" :disabled="saving" @click="registrationMode(false)">返回登录</button>
      </form>
        <form v-else class="flex flex-col gap-4" @submit.prevent="handleSubmit">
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
          <button v-if="enabled" type="button" :disabled="submitting" class="text-light-primary text-sm" @click="registrationMode(true)">注册账号</button>
        </form>

    </section>
  </main>
</template>

<style scoped>
.reg-input {width:100%;min-width:0;border:1px solid var(--color-light-outline-variant,#b8bdca);border-radius:.25rem;padding:.55rem .85rem;color:inherit;background:transparent;}
</style>
