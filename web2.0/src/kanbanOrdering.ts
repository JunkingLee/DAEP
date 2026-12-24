import type { TaskItem } from './types';
export type KanbanMode='recommended'|'created';
const terminal=new Set(['DONE','CLOSED','ARCHIVED','CANCELLED']);
const reasonLabels:Record<string,string>={STEP_PAUSED:'当前步骤已暂停',GATE_WAITING:'门禁待决策',DELIVERY_WAITING:'运行结束，任务待交付',SYSTEM_READY:'系统步骤待办理',MANUAL_READY:'人工步骤待办理'};
const priority:Record<string,number>={STEP_PAUSED:0,GATE_WAITING:1,DELIVERY_WAITING:1,SYSTEM_READY:1,MANUAL_READY:1};
function time(value:unknown):number|null {
  return typeof value==='string' && /(?:Z|[+-]\d\d:\d\d)$/.test(value) && Number.isFinite(Date.parse(value)) ? Date.parse(value):null;
}
export function attention(t:TaskItem,projectTasks:Map<string,TaskItem>) {
  if(terminal.has(t.status))return {rank:5,label:'',wait:null};
  if(t.status==='BLOCKED')return {rank:0,label:'任务已阻塞',wait:null};
  const reason=t.kanban_attention?.reason;
  if(reason && Object.prototype.hasOwnProperty.call(reasonLabels,reason))return {rank:priority[reason],label:reasonLabels[reason],wait:time(t.kanban_attention?.waiting_since)};
  if(t.status==='REVIEW')return {rank:1,label:'任务待审核',wait:null};
  const dependencies=t.dependencies||[];
  if(dependencies.some(id=>projectTasks.has(id)&&projectTasks.get(id)?.status!=='DONE'))return {rank:2,label:'有尚未完成的依赖',wait:null};
  if(!t.assignees?.length)return {rank:3,label:'未配置任务成员',wait:null};
  if(dependencies.some(id=>!projectTasks.has(id)))return {rank:4,label:'依赖状态未核实',wait:null};
  return {rank:4,label:'',wait:null};
}
function newer(a:number|null,b:number|null){return a===b?0:a===null?1:b===null?-1:b-a}
function older(a:number|null,b:number|null){return a===b?0:a===null?1:b===null?-1:a-b}
export function orderKanban(tasks:TaskItem[],context:Map<string,TaskItem>,mode:KanbanMode) {
  return [...tasks].sort((a,b)=>{
    if(mode==='recommended') {
      if(a.status==='DONE' && b.status==='DONE') {
        const dated=newer(time(a.kanban_attention?.completed_at),time(b.kanban_attention?.completed_at));
        if(dated)return dated;
      } else {
        const x=attention(a,context),y=attention(b,context);
        if(x.rank!==y.rank)return x.rank-y.rank;
        if(x.wait!==y.wait)return x.wait===null?1:y.wait===null?-1:x.wait-y.wait;
      }
    }
    const byCreated=mode==='recommended' && !terminal.has(a.status) && !terminal.has(b.status) ? older : newer;
    return byCreated(time(a.created_at),time(b.created_at)) || (a.id<b.id?-1:a.id>b.id?1:0);
  });
}
