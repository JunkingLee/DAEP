export type ArtifactDecision={project_id:string;task_id:string;task_title:string;artifact_version_id:string;version_number:number;run_id:string|null;
 review_status:'PENDING'|'APPROVED'|'REJECTED';can_review:boolean;created_at:string;reviewed_at:string|null;reviewed_by_member_id:string|null};
export function readArtifactDecision(x:ArtifactDecision,pid:string,expected?:{task:string;version:string;run:string}) {
 if(!x || x.project_id!==pid || !x.task_id || !x.artifact_version_id || typeof x.task_title!=='string' || !Number.isSafeInteger(x.version_number) || x.version_number<1 ||
   !(x.run_id===null || (typeof x.run_id==='string' && !!x.run_id)) ||
   typeof x.can_review!=='boolean' || !['PENDING','APPROVED','REJECTED'].includes(x.review_status) || (x.can_review && x.review_status!=='PENDING') ||
   (expected && (x.task_id!==expected.task || x.artifact_version_id!==expected.version || (x.run_id||'')!==expected.run)))throw Error('制品审批对象不匹配');
 return x;
}
export const artifactPath=(pid:string,tid:string,vid:string)=>'/api/v1/projects/'+encodeURIComponent(pid)+'/tasks/'+encodeURIComponent(tid)+'/artifact-decisions/'+encodeURIComponent(vid);
export function artifactHash(a:ArtifactDecision) {
 const q=new URLSearchParams({project:a.project_id,task:a.task_id,decision:'artifact',version:a.artifact_version_id});
 if(a.run_id)q.set('run',a.run_id);
 return '#handoff?'+q;
}
export type QaState='PENDING'|'DECIDED'|'NOT_READY'|'READ_ONLY';
export type QaDecision={project_id:string;requirement_id:string;title:string;state:QaState;ready_for_acceptance:boolean;
  decision:{event_id:string;decision:'APPROVE'|'REJECT';decided_at:string}|null};
export type QaPage={project_id:string;items:QaDecision[];has_more:boolean;next_offset:number|null};
export const qaLabel=(q:QaDecision)=>q.decision?(q.decision.decision==='APPROVE'?'QA 已通过':'QA 已驳回'):
  q.state==='PENDING'?'待独立 QA 验收':q.state==='NOT_READY'?'尚不满足验收条件':'仅可查看';
export function checkDecision(q:QaDecision, pid:string, rid?:string, event?:string){
  if(!q || q.project_id!==pid || !q.requirement_id || (rid && q.requirement_id!==rid)
    || typeof q.title!=='string' || typeof q.ready_for_acceptance!=='boolean'
    || !['PENDING','DECIDED','NOT_READY','READ_ONLY'].includes(q.state)
    || (q.decision!=null && (!['APPROVE','REJECT'].includes(q.decision.decision)||!q.decision.event_id||!q.decision.decided_at))
    || (q.state==='PENDING' && (q.decision!=null || !q.ready_for_acceptance)) || (q.state==='DECIDED' && !q.decision) || (event && q.decision?.event_id!==event)) throw Error('验收记录与原事项不匹配');
  return q;
}
export function qaPath(pid:string,rid?:string,event?:string) {
  return '/api/v1/projects/'+encodeURIComponent(pid)+'/qa-decisions'+(rid?'/'+encodeURIComponent(rid):'')
    +(event?'?'+new URLSearchParams({event_id:event}):'');
}
export function qaHash(pid:string,q:QaDecision,historical:boolean) {
  const s=new URLSearchParams({project:pid,requirement:q.requirement_id,decision:'qa'});
  if(historical && q.decision)s.set('event',q.decision.event_id);
  return '#handoff?'+s;
}
