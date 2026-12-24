<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue';
import { formatSlaDuration, workflowNodeTypeMeta } from '../api';
import type { WorkflowNodeType, WorkflowStage } from '../types';

const props = withDefaults(
  defineProps<{
    stages: WorkflowStage[];
    selectedKey: string;
    readonly?: boolean;
    memberNames?: Record<string, string>;
    agentNames?: Record<string, string>;
  }>(),
  {
    readonly: false,
  }
);

const emit = defineEmits<{
  select: [key: string];
  'select-gate': [key: string];
  'move-node': [key: string, pos: { x: number; y: number }];
  'connect-next': [fromKey: string, toKey: string];
  'connect-reject': [fromKey: string, toKey: string];
  'disconnect-next': [fromKey: string, toKey: string];
  'disconnect-reject': [fromKey: string];
  'drop-new-node': [nodeType: WorkflowNodeType, pos: { x: number; y: number }];
  'auto-layout': [];
  'sync-order': [];
}>();

const NODE_W = 208;
const NODE_H = 110;
const GRID_SNAP = 12;

const viewportRef = ref<HTMLElement | null>(null);
const zoom = ref<0.85 | 1 | 1.15>(1);
function changeZoom(event: Event) {
  const next=Number((event.target as HTMLSelectElement | null)?.value);
  if(next===0.85 || next===1 || next===1.15) zoom.value=next;
}
function nodeActor(st: WorkflowStage) {
  const cfg = st.node_config;
  const memberIds = cfg?.actor_member_ids || [];
  const members = memberIds.map(id => props.memberNames?.[id] || id).join('、');
  switch (cfg?.node_type || st.node_type) {
    case 'AGENT': return [st.agent_id ? (props.agentNames?.[st.agent_id] || st.agent_id) : '未指定 Agent', cfg?.agent_profile_key || '未配置 Profile'].join(' · ');
    case 'MANUAL': return members || '未指定执行成员';
    case 'SCRIPT': return cfg?.script_registry_key || '未配置脚本';
    case 'SUBWORKFLOW': return cfg?.subworkflow_template_id || '未配置子流程';
    case 'CONDITION': return cfg?.condition_rules?.length ? `${cfg.condition_rules.length} 条条件` : '未配置条件';
    case 'SYSTEM': return '系统步骤';
    default: return '未配置执行方式';
  }
}

const paletteOpen = ref(false);
const hoveredEdgeId = ref<string | null>(null);

const PALETTE_ITEMS: Array<{ type: WorkflowNodeType; label: string; icon: string; desc: string }> = [
  { type: 'MANUAL', label: '人工执行', icon: 'person', desc: '由成员人工执行并推进流程' },
  { type: 'AGENT', label: 'Agent 执行', icon: 'smart_toy', desc: '引用服务端注册的 Agent Profile' },
  { type: 'SCRIPT', label: '受控脚本', icon: 'terminal', desc: '引用服务端登记的 Script Registry Key' },
  { type: 'CONDITION', label: '条件分支', icon: 'account_tree', desc: '使用声明式条件规则进行判断' },
  { type: 'SUBWORKFLOW', label: '子流程', icon: 'account_tree', desc: '引用受控 Workflow 模板并限制嵌套深度' },
  { type: 'SYSTEM', label: '系统节点', icon: 'settings', desc: '系统治理节点；DONE 固定为终态' },
];

function getNodePos(stage: WorkflowStage, fallbackIdx: number): { x: number; y: number } {
  if (stage.position && Number.isFinite(stage.position.x) && Number.isFinite(stage.position.y)) {
    return stage.position;
  }
  const col = fallbackIdx % 3;
  const row = Math.floor(fallbackIdx / 3);
  return {
    x: 48 + col * 252,
    y: 56 + row * 184,
  };
}

const positionedStages = computed(() =>
  props.stages.map((st, idx) => ({
    stage: st,
    pos: getNodePos(st, idx),
  }))
);

const posMap = computed(() => {
  const m = new Map<string, { x: number; y: number }>();
  for (const item of positionedStages.value) {
    m.set(item.stage.key, item.pos);
  }
  return m;
});

const canvasBounds = computed(() => {
  let maxX = 900;
  let maxY = 440;
  for (const item of positionedStages.value) {
    maxX = Math.max(maxX, item.pos.x + NODE_W + 140);
    maxY = Math.max(maxY, item.pos.y + NODE_H + 140);
  }
  return { width: maxX, height: maxY };
});

interface EdgeGeometry {
  id: string;
  kind: 'next' | 'reject';
  ordinary: boolean;
  gate: boolean;
  fromKey: string;
  toKey: string;
  path: string;
  midX: number;
  midY: number;
}

const edges = computed<EdgeGeometry[]>(() => {
  const list: EdgeGeometry[] = [];
  for (const st of props.stages) {
    const from = posMap.value.get(st.key);
    if (!from) continue;

    const gate = st.node_config?.gate;
    const approved = gate?.enabled ? gate.approved_next_key : '';
    const rejected = gate?.enabled ? gate.rejected_next_key : '';
    const normal = new Set(st.next_keys || []);
    const nextTargets = new Set(normal);
    if (approved) nextTargets.add(approved);
    for (const targetKey of nextTargets) {
      const to = posMap.value.get(targetKey);
      if (!to) continue;
      const sx = from.x + NODE_W;
      const sy = from.y + NODE_H / 2;
      const tx = to.x;
      const ty = to.y + NODE_H / 2;
      const dx = Math.max(48, Math.abs(tx - sx) * 0.45);
      const c1x = sx + dx;
      const c1y = sy;
      const c2x = tx - dx;
      const c2y = ty;
      let path = `M ${sx} ${sy} C ${c1x} ${c1y}, ${c2x} ${c2y}, ${tx} ${ty}`;
      let midX = 0.125 * sx + 0.375 * c1x + 0.375 * c2x + 0.125 * tx;
      let midY = 0.125 * sy + 0.375 * c1y + 0.375 * c2y + 0.125 * ty;
      // Preserve port direction; take the clear gutter between rows, or above
      // a row for backward/non-adjacent edges. Geometry never changes topology.
      if (Math.abs(ty-sy) >= NODE_H+28 || (Math.abs(ty-sy)<24 && (tx<=sx || tx-sx>80))) {
        const crossRow = Math.abs(ty-sy)>=NODE_H+28;
        const laneY = crossRow ? (sy+ty)/2 : Math.max(8,Math.min(from.y,to.y)-24);
        const right = sx+18;
        const left = Math.max(8,tx-18);
        const sign = laneY>=sy?1:-1, endSign = ty>=laneY?1:-1;
        path = `M ${sx} ${sy} Q ${right} ${sy} ${right} ${sy+sign*10}
          L ${right} ${laneY-sign*8} Q ${right} ${laneY} ${right+(left>=right?8:-8)} ${laneY}
          L ${left+(left>=right?-8:8)} ${laneY} Q ${left} ${laneY} ${left} ${laneY+endSign*8}
          L ${left} ${ty-endSign*10} Q ${left} ${ty} ${tx} ${ty}`;
        midX=(right+left)/2;midY=laneY;
      }
      list.push({
        id: `next:${st.key}->${targetKey}`,
        kind: 'next',
        ordinary: normal.has(targetKey),
        gate: approved === targetKey,
        fromKey: st.key,
        toKey: targetKey,
        path,
        midX,
        midY,
      });
    }

    const rejectTargets = new Set([st.reject_target_key, rejected].filter((key): key is string => !!key));
    for (const targetKey of rejectTargets) {
      const to = posMap.value.get(targetKey);
      if (to) {
        const sx = from.x + NODE_W / 2;
        const sy = from.y + NODE_H;
        const tx = to.x + NODE_W / 2;
        const ty = to.y + NODE_H;
        const drop = Math.max(58, Math.min(115, Math.abs(sx - tx) * 0.16 + 48));
        const c1y = sy + drop;
        const c2y = ty + drop;
        const path = targetKey === st.key ? `M ${sx-12} ${sy} C ${sx-65} ${c1y}, ${sx+65} ${c2y}, ${tx+12} ${ty}` : `M ${sx} ${sy} C ${sx} ${c1y}, ${tx} ${c2y}, ${tx} ${ty}`;
        const midX = (sx + tx) / 2;
        const midY = 0.125 * sy + 0.375 * c1y + 0.375 * c2y + 0.125 * ty;
        list.push({
          id: `reject:${st.key}->${targetKey}`,
          kind: 'reject',
          ordinary: st.reject_target_key === targetKey,
          gate: rejected === targetKey,
          fromKey: st.key,
          toKey: targetKey,
          path,
          midX,
          midY,
        });
      }
    }
  }
  return list;
});

// Dragging node or drawing connection edge via pointer events
const dragNode = ref<{
  key: string;
  startClientX: number;
  startClientY: number;
  origX: number;
  origY: number;
} | null>(null);

const wireDraft = ref<{
  kind: 'next' | 'reject';
  fromKey: string;
  startClientX: number;
  startClientY: number;
  sx: number;
  sy: number;
  tx: number;
  ty: number;
} | null>(null);

const wireDraftPath = computed(() => {
  const w = wireDraft.value;
  if (!w) return '';
  if (w.kind === 'reject') {
    const c1y = w.sy + 64;
    const c2y = w.ty + 64;
    return `M ${w.sx} ${w.sy} C ${w.sx} ${c1y}, ${w.tx} ${c2y}, ${w.tx} ${w.ty}`;
  }
  const dx = Math.max(44, Math.abs(w.tx - w.sx) * 0.4);
  return `M ${w.sx} ${w.sy} C ${w.sx + dx} ${w.sy}, ${w.tx - dx} ${w.ty}, ${w.tx} ${w.ty}`;
});

function clientToCanvas(clientX: number, clientY: number): { x: number; y: number } {
  const vp = viewportRef.value;
  if (!vp) return { x: 100, y: 100 };
  const rect = vp.getBoundingClientRect();
  return {
    x: (clientX - rect.left + vp.scrollLeft) / zoom.value,
    y: (clientY - rect.top + vp.scrollTop) / zoom.value,
  };
}

function snap(v: number, min = 20): number {
  return Math.max(min, Math.round(v / GRID_SNAP) * GRID_SNAP);
}

function onNodePointerDown(e: PointerEvent, st: WorkflowStage, pos: { x: number; y: number }) {
  if (e.button !== 0) return;
  emit('select', st.key);
  if (props.readonly) return;
  dragNode.value = {
    key: st.key,
    startClientX: e.clientX,
    startClientY: e.clientY,
    origX: pos.x,
    origY: pos.y,
  };
  window.addEventListener('pointermove', onWindowPointerMove);
  window.addEventListener('pointerup', onWindowPointerUp);
}

function onHandlePointerDown(e: PointerEvent, kind: 'next' | 'reject', st: WorkflowStage, pos: { x: number; y: number }) {
  if (props.readonly || e.button !== 0) return;
  e.stopPropagation();
  emit('select', st.key);
  const sx = kind === 'next' ? pos.x + NODE_W : pos.x + NODE_W / 2;
  const sy = kind === 'next' ? pos.y + NODE_H / 2 : pos.y + NODE_H;
  const cur = clientToCanvas(e.clientX, e.clientY);
  wireDraft.value = { kind, fromKey: st.key, startClientX: e.clientX, startClientY: e.clientY, sx, sy, tx: cur.x, ty: cur.y };
  window.addEventListener('pointermove', onWindowPointerMove);
  window.addEventListener('pointerup', onWindowPointerUp);
}

function onWindowPointerMove(e: PointerEvent) {
  if (props.readonly) { cancelGesture(); return; }
  if (dragNode.value) {
    const dx = (e.clientX - dragNode.value.startClientX) / zoom.value;
    const dy = (e.clientY - dragNode.value.startClientY) / zoom.value;
    emit('move-node', dragNode.value.key, {
      x: snap(dragNode.value.origX + dx, 24),
      y: snap(dragNode.value.origY + dy, 24),
    });
  } else if (wireDraft.value) {
    const p = clientToCanvas(e.clientX, e.clientY);
    wireDraft.value.tx = p.x;
    wireDraft.value.ty = p.y;
  }
}

function findNodeKeyAtClientPoint(clientX: number, clientY: number): string | null {
  const pt = clientToCanvas(clientX, clientY);
  for (const item of positionedStages.value) {
    if (
      pt.x >= item.pos.x - 10 &&
      pt.x <= item.pos.x + NODE_W + 10 &&
      pt.y >= item.pos.y - 10 &&
      pt.y <= item.pos.y + NODE_H + 10
    ) {
      return item.stage.key;
    }
  }
  return null;
}

function cancelGesture() {
  window.removeEventListener('pointermove', onWindowPointerMove);
  window.removeEventListener('pointerup', onWindowPointerUp);
  wireDraft.value = null;
  dragNode.value = null;
}
watch(() => props.readonly, value => { if (value) { cancelGesture(); paletteOpen.value=false; } }, { flush: 'sync' });
function onWindowPointerUp(e: PointerEvent) {
  if (props.readonly) { cancelGesture(); return; }
  if (wireDraft.value && Math.hypot(e.clientX - wireDraft.value.startClientX, e.clientY - wireDraft.value.startClientY) > 6) {
    const targetKey = findNodeKeyAtClientPoint(e.clientX, e.clientY);
    if (targetKey && (targetKey !== wireDraft.value.fromKey || (wireDraft.value.kind === 'reject' && props.stages.some(st => st.key === targetKey && (st.node_config?.node_type || st.node_type) === 'AGENT')))) {
      if (wireDraft.value.kind === 'next') {
        emit('connect-next', wireDraft.value.fromKey, targetKey);
      } else if (targetKey !== 'DONE') {
        emit('connect-reject', wireDraft.value.fromKey, targetKey);
      }
    }
  }
  cancelGesture();
}

onUnmounted(cancelGesture);

// HTML5 Drag & Drop from Node Palette onto Canvas
function onPaletteDragStart(e: DragEvent, nodeType: WorkflowNodeType) {
  if (props.readonly || !e.dataTransfer) return;
  e.dataTransfer.setData('application/x-daep-node-type', nodeType);
  e.dataTransfer.effectAllowed = 'copy';
}

function onCanvasDrop(e: DragEvent) {
  if (props.readonly || !e.dataTransfer) return;
  const nodeType = e.dataTransfer.getData('application/x-daep-node-type') as WorkflowNodeType;
  if (!nodeType) return;
  const p = clientToCanvas(e.clientX, e.clientY);
  emit('drop-new-node', nodeType, {
    x: snap(p.x - NODE_W / 2, 24),
    y: snap(p.y - NODE_H / 2, 24),
  });
}

function quickAddFromPalette(nodeType: WorkflowNodeType) {
  if (props.readonly) return;
  const maxX = positionedStages.value.reduce((m, item) => Math.max(m, item.pos.x), 40);
  emit('drop-new-node', nodeType, { x: snap(maxX + 40, 24), y: 204 });
}

function removeEdge(edge: EdgeGeometry) {
  if (props.readonly || !edge.ordinary) return;
  if (edge.kind === 'next') {
    emit('disconnect-next', edge.fromKey, edge.toKey);
  } else {
    emit('disconnect-reject', edge.fromKey);
  }
}
function edgeLabel(edge: EdgeGeometry) {
  const labels = [];
  if (edge.ordinary) {
    const from = props.stages.find(st => st.key === edge.fromKey);
    labels.push(edge.kind === 'next' ? '普通推进' : (from?.node_config?.node_type || from?.node_type) === 'AGENT' ? '退回目标（含制品审核）' : '普通退回');
  }
  if (edge.gate) labels.push(edge.kind === 'next' ? '门禁通过' : '门禁驳回');
  return labels.join(' / ');
}
function selectEdge(edge: EdgeGeometry) {
  if (edge.gate && !props.readonly) emit('select-gate',edge.fromKey);
  else emit('select',edge.fromKey);
}
</script>

<template>
  <div class="border border-light-outline-variant rounded-lg overflow-hidden bg-light-surface-container-lowest flex flex-col">
    <!-- Top Palette & Canvas Toolbar -->
    <div class="px-3.5 py-2.5 border-b border-light-outline-variant bg-light-surface-container-low/60 flex flex-wrap items-center justify-between gap-2.5">
      <div v-if="!readonly" class="flex items-center gap-2">
        <button type="button" class="h-8 px-3 rounded bg-light-primary text-light-on-primary text-sm font-medium"
          :aria-expanded="paletteOpen" @click="paletteOpen = !paletteOpen">＋ 添加节点</button>
        <span class="text-xs text-light-on-surface-variant">{{ stages.length }} 个节点</span>
      </div>
      <div v-else class="text-[12px] text-light-on-surface-variant">
        只读拓扑画布 · 点击任意节点可查看详情
      </div>

      <div class="flex flex-wrap items-center gap-2 shrink-0">
        <label class="inline-flex items-center gap-1 text-xs text-light-on-surface-variant">
          缩放
          <select :value="zoom" @change="changeZoom" aria-label="画布缩放"
            class="h-8 px-2 rounded border border-light-outline-variant bg-light-surface-container-lowest text-xs tabular-nums">
            <option v-for="z in ([0.85, 1, 1.15] as const)" :key="z" :value="z">{{ Math.round(z * 100) }}%</option>
          </select>
        </label>

        <button
          v-if="!readonly"
          type="button"
          class="h-7 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[11px] font-medium text-light-on-surface hover:bg-light-surface-container-low inline-flex items-center gap-1"
          @click="emit('auto-layout')"
        >
          <span class="material-symbols-outlined text-[14px]" aria-hidden="true">auto_fix_high</span>
          <span>自动排布</span>
        </button>
        <button
          v-if="!readonly"
          type="button"
          title="按画布从上到下、同一行从左到右同步任务看板列顺序"
          class="h-7 px-2.5 rounded border border-light-outline-variant bg-light-surface-container-lowest text-[11px] font-medium text-light-on-surface hover:bg-light-surface-container-low inline-flex items-center gap-1"
          @click="emit('sync-order')"
        >
          <span class="material-symbols-outlined text-[14px]" aria-hidden="true">view_column</span>
          <span>同步看板列序</span>
        </button>
      </div>
    </div>

    <div v-if="!readonly && paletteOpen" role="group" aria-label="可添加节点"
      class="px-3 py-2 border-b border-light-outline-variant bg-light-surface-container-lowest flex flex-wrap items-center gap-2"
      @keydown.esc.stop.prevent="paletteOpen = false">
      <span class="text-xs text-light-on-surface-variant">点击添加或拖入画布：</span>
      <button v-for="item in PALETTE_ITEMS" :key="item.type" type="button" draggable="true"
        :title="`${item.desc}（拖入画布或点击添加）`"
        class="inline-flex items-center gap-1 px-2 py-1 rounded border border-light-outline-variant text-xs font-medium hover:border-light-primary cursor-grab"
        @dragstart="onPaletteDragStart($event, item.type)"
        @click="quickAddFromPalette(item.type); paletteOpen = false">
        <span class="material-symbols-outlined text-sm text-light-primary" aria-hidden="true">{{ item.icon }}</span>
        {{ item.label }}
      </button>
    </div>

    <!-- Interactive Dot-Grid Canvas -->
    <div
      ref="viewportRef"
      class="relative min-h-[430px] h-[60vh] overflow-auto select-none"
      style="background-color: #f8f9fa; background-image: radial-gradient(#cbd5e1 1px, transparent 1px); background-size: 20px 20px;"
      @dragover.prevent
      @drop.prevent="onCanvasDrop"
    >
      <div
        class="relative"
        :style="{
          width: `${canvasBounds.width * zoom}px`,
          height: `${canvasBounds.height * zoom}px`,
        }"
      >
        <div
          class="absolute top-0 left-0 origin-top-left"
          :style="{
            width: `${canvasBounds.width}px`,
            height: `${canvasBounds.height}px`,
            transform: `scale(${zoom})`,
          }"
        >
          <!-- SVG Connectors Layer -->
          <svg
            :width="canvasBounds.width"
            :height="canvasBounds.height"
            class="absolute inset-0 pointer-events-none"
          >
            <defs>
              <marker id="wf-arrow-next" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                <path d="M 0 1 L 7 4 L 0 7 z" fill="#1a73e8" />
              </marker>
              <marker id="wf-arrow-reject" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">
                <path d="M 0 1 L 7 4 L 0 7 z" fill="#d93025" />
              </marker>
            </defs>

            <g v-for="edge in edges" :key="edge.id">
              <path
                :d="edge.path"
                fill="none"
                :stroke="edge.kind === 'reject' ? '#d93025' : '#1a73e8'"
                :stroke-width="hoveredEdgeId === edge.id || selectedKey === edge.fromKey ? 3.25 : 2.15"
                :stroke-dasharray="edge.kind === 'reject' ? '5 4' : undefined"
                :marker-end="edge.kind === 'reject' ? 'url(#wf-arrow-reject)' : 'url(#wf-arrow-next)'"
                opacity="0.88"
              />
              <!-- Both semantics remain intact even if the paths visually coincide. -->
              <path
                :d="edge.path"
                fill="none"
                stroke="transparent"
                stroke-width="16"
                class="pointer-events-auto cursor-pointer"
                @mouseenter="hoveredEdgeId = edge.id"
                @mouseleave="hoveredEdgeId = null"
                @click.stop="selectEdge(edge)"
              />
              <g role="button" tabindex="0" :aria-label="`${edge.fromKey} 到 ${edge.toKey}：${edgeLabel(edge)}`"
                :data-edge-kind="edge.gate ? (edge.ordinary ? 'ordinary-and-gate' : 'gate') : 'ordinary'"
                class="pointer-events-auto cursor-pointer" @click.stop="selectEdge(edge)"
                @keydown.enter.prevent="selectEdge(edge)" @keydown.space.prevent="selectEdge(edge)">
                <title>{{ edgeLabel(edge) }}</title>
                <circle :cx="edge.midX" :cy="edge.midY" r="8" fill="transparent"/>
                <text v-if="edge.gate || edge.kind === 'reject'" :x="edge.midX" :y="edge.midY - 7" text-anchor="middle" font-size="11" font-weight="600"
                  paint-order="stroke" stroke="#f8f9fa" stroke-width="5" stroke-linejoin="round"
                  :fill="edge.kind === 'reject' ? '#b42318' : '#174ea6'">{{ edgeLabel(edge) }}</text>
              </g>
              <g v-if="!readonly && edge.ordinary && (hoveredEdgeId === edge.id || edge.fromKey === selectedKey)"
                role="button" tabindex="0" :aria-label="`断开普通${edge.kind === 'next' ? '推进' : '退回'}连线：${edge.fromKey} 到 ${edge.toKey}`"
                class="pointer-events-auto cursor-pointer"
                @mouseenter="hoveredEdgeId = edge.id" @mouseleave="hoveredEdgeId = null"
                @keydown.enter.prevent="removeEdge(edge)" @keydown.space.prevent="removeEdge(edge)"
                @click.stop="removeEdge(edge)">
                <circle :cx="edge.midX" :cy="edge.midY + 9" r="10" fill="#fff"
                  :stroke="edge.kind === 'reject' ? '#b42318' : '#174ea6'" stroke-width="1.5"/>
                <text :x="edge.midX" :y="edge.midY + 13" text-anchor="middle" font-size="13" font-weight="700"
                  :fill="edge.kind === 'reject' ? '#b42318' : '#174ea6'">×</text>
              </g>
            </g>

            <!-- Live Draft Connection Line -->
            <path
              v-if="wireDraft"
              :d="wireDraftPath"
              fill="none"
              :stroke="wireDraft.kind === 'reject' ? '#d93025' : '#1a73e8'"
              stroke-width="2"
              stroke-dasharray="5 4"
            />
          </svg>

          <!-- Draggable Node Cards -->
          <div
            v-for="{ stage: st, pos } in positionedStages"
            :key="st.key"
            class="absolute rounded-lg border bg-light-surface-container-lowest px-3 py-2 flex flex-col justify-between transition-shadow"
            :class="[
              selectedKey === st.key
                ? 'border-light-primary ring-2 ring-light-primary z-20 shadow-md'
                : 'border-light-outline-variant hover:border-light-outline z-10',
              readonly ? 'cursor-pointer' : 'cursor-grab active:cursor-grabbing',
            ]"
            :style="{
              left: `${pos.x}px`,
              top: `${pos.y}px`,
              width: `${NODE_W}px`,
              height: `${NODE_H}px`,
            }"
            role="button" tabindex="0" :aria-label="`节点 ${st.name}`" :aria-pressed="selectedKey === st.key"
            @keydown.enter.self.prevent="emit('select',st.key)" @keydown.space.self.prevent="emit('select',st.key)"
            @pointerdown="onNodePointerDown($event, st, pos)"
          >
            <!-- Left Input Anchor Indicator -->
            <span
              class="absolute -left-[6px] top-1/2 -translate-y-1/2 w-3 h-3 rounded-full border-2 border-light-surface-container-lowest bg-light-outline"
              aria-hidden="true"
            />

            <div class="space-y-1 min-w-0">
              <div class="flex items-center justify-between gap-1 text-[10px] text-light-on-surface-variant">
                <span class="inline-flex items-center gap-1 font-medium text-light-primary truncate">
                  <span class="material-symbols-outlined text-[13px]" aria-hidden="true">
                    {{ workflowNodeTypeMeta(st.node_type).icon }}
                  </span>
                  <span>{{ workflowNodeTypeMeta(st.node_type).shortLabel }}</span>
                </span>
                <span class="font-mono tabular-nums text-light-outline shrink-0">#{{ st.order }}</span>
              </div>
              <div class="text-[13px] font-semibold text-light-on-surface truncate">{{ st.name }}</div>
              <div class="text-[11px] text-light-on-surface-variant truncate" :title="nodeActor(st)">{{ nodeActor(st) }}</div>
              <div class="font-mono text-[10px] text-light-on-surface-variant truncate">
                {{ st.key }}
                <span v-if="st.node_config?.gate?.enabled"> · 门禁审核</span>
                <span v-else-if="st.approval_member_id"> · 传统审核:{{ props.memberNames?.[st.approval_member_id] || st.approval_member_id }}</span>
                <span v-else-if="st.approval_role && st.approval_role !== 'none'"> · 传统审核:{{ st.approval_role }}</span>
              </div>
            </div>

            <div class="pt-1.5 border-t border-light-outline-variant/60 flex items-center justify-between text-[10px] font-mono tabular-nums text-light-on-surface-variant">
              <span>SLA {{ formatSlaDuration(st.sla_seconds) }}</span>
              <span v-if="st.reject_target_key" class="text-light-error">↩ {{ st.reject_target_key }}</span>
              <span v-else>{{ st.next_keys.length ? `→ ${st.next_keys.length} 普通出口` : '无普通出口' }}</span>
            </div>

            <!-- Right Forward Output Handle (Drag to connect next_keys) -->
            <button
              v-if="!readonly"
              type="button"
              title="按住拖向其他节点以建立推进流转连线"
              aria-label="拖出推进连线"
              class="absolute -right-[7px] top-1/2 -translate-y-1/2 w-3.5 h-3.5 rounded-full border-2 border-light-surface-container-lowest bg-light-primary hover:scale-125 transition-transform cursor-crosshair"
              @pointerdown="onHandlePointerDown($event, 'next', st, pos)"
            />

            <!-- Bottom Reject/Loop-back Handle (Drag to set reject_target_key) -->
            <button
              v-if="!readonly && st.key !== 'DONE'"
              type="button"
              title="按住拖向目标节点以设置不通过/退回环路"
              aria-label="拖出退回连线"
              class="absolute left-1/2 -bottom-[7px] -translate-x-1/2 w-3.5 h-3.5 rounded-full border-2 border-light-surface-container-lowest bg-light-error hover:scale-125 transition-transform cursor-crosshair"
              @pointerdown="onHandlePointerDown($event, 'reject', st, pos)"
            />
          </div>
        </div>
      </div>
    </div>

    <!-- Bottom Legend Hint -->
    <div class="px-3.5 py-2 border-t border-light-outline-variant bg-light-surface-container-low/40 flex flex-wrap items-center justify-between gap-2 text-[11px] text-light-on-surface-variant">
      <div class="flex flex-wrap items-center gap-4">
        <span class="inline-flex items-center gap-1.5">
          <span class="w-2.5 h-2.5 rounded-full bg-light-primary inline-block" />
          右侧蓝点拖向目标节点 = 推进连线 (next_keys)
        </span>
        <span class="inline-flex items-center gap-1.5">
          <span class="w-2.5 h-2.5 rounded-full bg-light-error inline-block" />
          底部红点拖向目标节点 = 退回环路 (reject_target_key)
        </span>
        <span>门禁通过 / 门禁驳回：发布版门禁分支；普通连线不等于门禁。</span>
        <span v-if="!readonly">点击连线定位配置；× 仅删除普通连线 · 拖拽卡片调整位置</span>
      </div>
    </div>
  </div>
</template>
