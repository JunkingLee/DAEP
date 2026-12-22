import { computed, readonly, ref } from 'vue';

declare const __DAEP_WEB_REVISION__: string | null;

function fullRevision(value: unknown): string | null {
  return typeof value === 'string' && /^[0-9a-f]{40}$/i.test(value) ? value.toLowerCase() : null;
}

const webRevision = !import.meta.env.DEV && typeof __DAEP_WEB_REVISION__ !== 'undefined'
  ? fullRevision(__DAEP_WEB_REVISION__) : null;
const webAsset = ref<string | null>(null);
const backendRevision = ref<string | null>(null);
const refreshNotice = ref(false);
let installed = false;
let probe: Promise<void> | undefined;

export const webBuild = {
  revision: webRevision,
  backendRevision: readonly(backendRevision),
  asset: readonly(webAsset),
  refreshNotice: readonly(refreshNotice),
  mismatch: computed(() => !!webRevision && !!backendRevision.value && webRevision !== backendRevision.value),
};

function productionEntry(): string | null {
  if (import.meta.env.DEV) return null;
  for (const script of document.querySelectorAll<HTMLScriptElement>('script[type="module"][src]')) {
    const src = new URL(script.src, location.href);
    if (src.origin !== location.origin) continue;
    const name = src.pathname.match(/(?:^|\/)assets\/([a-z0-9_.-]+-[a-z0-9_-]{6,}\.js)$/i)?.[1];
    if (name) return name;
  }
  return null;
}

async function readBackendRevision(): Promise<void> {
  const controller = new AbortController();
  let timer: number | undefined;
  try {
    const result = await Promise.race([
      (async () => {
        const response = await fetch('/health', {
          credentials: 'omit', cache: 'no-store', redirect: 'error', signal: controller.signal,
        });
        if (!response.ok) return null;
        const body: unknown = await response.json();
        return body && typeof body === 'object' && 'revision' in body ? fullRevision(body.revision) : null;
      })(),
      new Promise<null>(resolve => { timer = window.setTimeout(() => {
        controller.abort();
        resolve(null);
      }, 3000); }),
    ]);
    backendRevision.value = result;
  } catch {
    backendRevision.value = null;
  } finally {
    if (timer !== undefined) window.clearTimeout(timer);
  }
}

function refreshBackendRevision(): void {
  if (probe) return;
  const request = readBackendRevision();
  probe = request;
  void request.finally(() => { if (probe === request) probe = undefined; });
}

export function installWebBuildListeners(): void {
  if (installed || typeof window === 'undefined') return;
  installed = true;
  webAsset.value = productionEntry();
  window.addEventListener('vite:preloadError', () => {
    // Do not reload or mutate storage; leave existing async error handling intact.
    refreshNotice.value = true;
    refreshBackendRevision();
  });
  refreshBackendRevision();
}
