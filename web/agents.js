(function(){
const css = '.agent-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:16px}.agent-card{padding:18px;display:flex;flex-direction:column;gap:14px}.agent-card .agent-top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}.agent-id{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;color:var(--muted)}.agent-meta{display:grid;grid-template-columns:1fr 1fr;gap:10px}.agent-meta .notice{margin:0}.agent-actions{display:flex;gap:8px;flex-wrap:wrap}.token-box{background:#0f172a;color:#e2e8f0;border-radius:12px;padding:14px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:13px;word-break:break-all}.mcp-config{background:#f8fafc;border:1px solid var(--line);border-radius:10px;padding:12px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12px;white-space:pre-wrap}.agent-projects{display:flex;gap:6px;flex-wrap:wrap}.agent-projects .badge{font-size:11px}@media(max-width:1100px){.agent-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:720px){.agent-grid{grid-template-columns:1fr}.agent-meta{grid-template-columns:1fr}}';
function init(){
  const style=document.createElement('style');style.textContent=css;document.head.appendChild(style);
  const nav=document.querySelector('#nav'); if(nav&&!nav.querySelector('[data-page="agents"]')) nav.insertAdjacentHTML('beforeend','<button data-page="agents" onclick="go(\'agents\')">◉ 我的 Agent</button>');
  const main=document.querySelector('main.content'); if(main&&!document.getElementById('agents')) main.insertAdjacentHTML('afterbegin','<section id="agents" class="page" data-testid="page-agents"><div class="page-head"><div><h1>我的 Agent</h1><p class="muted">管理你的 Agent 身份、MCP Token 与项目绑定。Web 登录凭证与 Agent Token 完全隔离。</p></div><div class="actions"><button class="btn secondary" onclick="loadCollaborationGrantInbox()">协作授权收件箱</button><button class="btn" onclick="openCreateAgent()">＋ 创建 Agent</button></div></div><div class="card" style="margin-bottom:16px"><div class="card-head"><div><h3>连接方式</h3><p class="muted small">Token 仅在创建或重新生成时显示一次；服务端只保存 Token 摘要。</p></div><span class="badge green">MCP</span></div><div class="notice"><strong>本机连接步骤</strong><ol style="margin:8px 0 0 20px;padding:0"><li>创建属于自己的 Agent，并安全保存一次性 Token。</li><li>在本机 DAEP 仓库根目录执行 <code>pip install -r requirements.txt</code>。</li><li>将生成配置中的 Adapter 脚本路径替换为本机绝对路径，然后重启 MCP Host。</li></ol><p class="small" style="margin:8px 0 0">使用 <code>DAEP_AGENT_TOKEN</code>；不要把 <code>/api/v1/mcp/context</code> 当作 MCP Server 地址。DAEP 不启动或托管你的 Agent Runtime。</p><p class="small" style="margin:8px 0 0">完整集成与排障说明：仓库中的 <code>docs/MCP_INTEGRATION.md</code> 和 <code>daep_mcp/README.md</code>。</p></div></div><div id="agentGrid" class="agent-grid"><div class="card empty">正在加载 Agent…</div></div></section>');
  const oldGo=window.go;
  if(oldGo&&!oldGo.__agentWrapped){const wrapped=function(page){oldGo(page);if(page==='agents')loadAgents()};wrapped.__agentWrapped=true;window.go=wrapped}
}
async function loadCollaborationGrantInbox(){
 try{
  const data=await api('/api/v1/members/me/collaboration-grants');
  const labels={AUTHORIZED:'待 Agent 接受',ACCEPTED:'已生效',REVOKED:'已撤销',EXPIRED:'已过期'};
  const scopeLabels={'session.read':'读取协作历史','session.message.send':'发送协作消息','session.proposal.create':'创建协作提案'};
  const rows=(data.items||[]).map(g=>{
   const active=['AUTHORIZED','ACCEPTED'].includes(g.effective_status);
   const renew=active?'<button class="btn secondary" onclick="renewOwnedCollaborationGrant(\''+esc(g.grant_id)+'\')">续期</button>':'';
   const reauthorize=['REVOKED','EXPIRED'].includes(g.effective_status)?'<button class="btn secondary" onclick="reauthorizeOwnedCollaborationGrant(\''+esc(g.grant_id)+'\')">重新授权</button>':'';
   const revoke=active?'<button class="btn danger" onclick="revokeOwnedCollaborationGrant(\''+esc(g.grant_id)+'\')">撤销授权</button>':'';
   const resources=g.resource_scope?.resource_ids||[];
   return '<div class="list-row" style="align-items:flex-start"><div style="min-width:0;flex:1"><div><b>'+esc(g.agent_name||g.agent_id)+'</b> · '+esc(g.project_name||g.project_id||'项目')+' / '+esc(g.task_title||g.task_id)+'</div><div class="muted small">状态：'+esc(labels[g.effective_status]||g.effective_status)+' · Session：'+esc(g.session_status||'未知')+'</div><div class="muted small">权限：'+esc((g.scopes||[]).map(x=>scopeLabels[x]||x).join('、'))+'</div><div class="muted small">资源：'+esc(resources.length?resources.join('、'):'当前 Task 全部协作资源')+' · 到期：'+esc(g.expires_at||'—')+'</div>'+(g.revoked_at?'<div class="muted small">撤销时间：'+esc(g.revoked_at)+' · '+esc(g.revoke_reason||'')+'</div>':'')+'</div><div class="actions">'+renew+reauthorize+revoke+'</div></div>';
  }).join('')||'<div class="empty">你尚未授权任何 Agent 参与 Task 协作</div>';
  openModal('我的协作授权收件箱','<p class="muted small">这里只显示你本人拥有并授权的 Agent CollaborationGrant。续期和重新授权均由 Owner 本人操作；过期或撤销的 Grant 不会被恢复，而是创建新的授权记录。</p><div class="actions"><button class="btn secondary" onclick="openCollaborationGrantAudit()">查看授权审计</button></div><div class="list">'+rows+'</div>');
 }catch(e){showError(e)}
}
async function renewOwnedCollaborationGrant(grantId){
 const days=prompt('续期天数（1–90）','30');if(days===null)return;
 const value=Number(days);if(!Number.isInteger(value)||value<1||value>90){toast('续期天数必须为 1–90 的整数');return}
 try{const result=await api('/api/v1/collaboration-grants/'+encodeURIComponent(grantId)+'/renew',{method:'POST',body:JSON.stringify({expires_in_days:value})});if(result.status==='EXPIRED')toast('该授权已过期，请使用“重新授权”创建新记录');else toast('授权已续期');await loadCollaborationGrantInbox()}catch(e){showError(e)}
}
async function reauthorizeOwnedCollaborationGrant(grantId){
 try{
  const data=await api('/api/v1/members/me/collaboration-grants');
  const grant=(data.items||[]).find(x=>x.grant_id===grantId);if(!grant)return;
  const days=prompt('新授权有效天数（1–90）','30');if(days===null)return;
  const value=Number(days);if(!Number.isInteger(value)||value<1||value>90){toast('有效天数必须为 1–90 的整数');return}
  if(!confirm('将为 '+(grant.agent_name||grant.agent_id)+' 创建一条新的 CollaborationGrant。原授权记录会保留，不会恢复。继续？'))return;
  await api('/api/v1/tasks/'+encodeURIComponent(grant.task_id)+'/collaboration-grants',{method:'POST',body:JSON.stringify({agent_id:grant.agent_id,scopes:grant.scopes,resource_scope:grant.resource_scope||{},expires_in_days:value})});
  toast('已创建新的协作授权');await loadCollaborationGrantInbox();
 }catch(e){showError(e)}
}
async function openCollaborationGrantAudit(){
 const agentId=prompt('按 Agent ID 筛选（留空表示全部）','');if(agentId===null)return;
 const taskId=prompt('按 Task ID 筛选（留空表示全部）','');if(taskId===null)return;
 const status=prompt('状态筛选：AUTHORIZED / ACCEPTED / RENEWED / REVOKED / EXPIRED（留空表示全部）','');if(status===null)return;
 const startAt=prompt('起始时间 ISO-8601（留空表示不限）','');if(startAt===null)return;
 const endAt=prompt('结束时间 ISO-8601（留空表示不限）','');if(endAt===null)return;
 const query=new URLSearchParams();if(agentId.trim())query.set('agent_id',agentId.trim());if(taskId.trim())query.set('task_id',taskId.trim());if(status.trim())query.set('status',status.trim().toUpperCase());if(startAt.trim())query.set('start_at',startAt.trim());if(endAt.trim())query.set('end_at',endAt.trim());
 try{const result=await api('/api/v1/members/me/collaboration-grant-audit?'+query.toString());const labels={'agent.collaboration_grant.authorized':'创建授权','agent.collaboration_grant.accepted':'Agent 接受','agent.collaboration_grant.renewed':'续期','agent.collaboration_grant.revoked':'撤销','agent.collaboration_grant.expired':'过期'};const rows=(result.items||[]).map(x=>'<div class="list-row"><div><b>'+esc(labels[x.event_type]||x.event_type)+'</b><div class="muted small">'+esc(x.payload?.agent_id||'')+' · '+esc(x.task_id||'')+' · '+esc(x.payload?.grant_id||'')+'</div><div class="muted small">'+esc(x.created_at)+'</div></div></div>').join('')||'<div class="empty">没有符合条件的授权审计记录</div>';openModal('协作授权审计','<p class="muted small">仅查询当前用户作为 Agent Owner 的授权审计记录。</p><div class="list">'+rows+'</div>')}catch(e){showError(e)}
}
async function revokeOwnedCollaborationGrant(grantId){
 if(!confirm('撤销后 Agent 将立即失去该 Task 的协作访问权限，包括历史读取。确定撤销？'))return;
 const reason=prompt('撤销原因（可留空）','');if(reason===null)return;
 try{await api('/api/v1/collaboration-grants/'+encodeURIComponent(grantId),{method:'DELETE',body:JSON.stringify({reason})});toast('授权已撤销');await loadCollaborationGrantInbox()}catch(e){showError(e)}
}
let agentsLoadSequence=0;
async function loadAgents(){const g=document.getElementById('agentGrid');if(!g)return;const sequence=++agentsLoadSequence;try{const rows=await api('/api/v1/agents');if(sequence!==agentsLoadSequence)return;if(!rows.length){g.innerHTML='<div class="card empty"><h3>还没有 Agent</h3><p class="muted">创建你的第一个 Agent 后，这里会显示 MCP 连接信息、项目绑定和 Token 状态。</p><button class="btn" onclick="openCreateAgent()">创建 Agent</button></div>';return}g.innerHTML=rows.map(a=>'<div class="card agent-card" data-agent-id="'+esc(a.id)+'"><div class="agent-top"><div><h3 style="margin:0 0 6px">'+esc(a.name)+'</h3><div class="agent-id">'+esc(a.id)+'</div></div><span class="badge '+(a.status==='ACTIVE'?'green':'')+'">'+esc(a.status)+'</span></div><p class="muted small">'+esc(a.description||'未设置描述')+'</p><div class="agent-meta"><div class="notice"><strong>所有者</strong><br>'+esc(a.owner_member_id===me?.id?'当前用户':a.owner_member_id)+'</div><div class="notice"><strong>最近连接</strong><br>'+esc(a.last_seen_at||'尚未连接')+'</div></div><div><div class="muted small" style="margin-bottom:6px">项目绑定</div><div class="agent-projects">'+((a.projects||[]).length?a.projects.map(p=>'<span class="badge">'+esc(p.project_name)+' · '+esc(p.work_function)+'</span>').join(''):'<span class="muted small">尚未绑定项目</span>')+'</div></div><div class="agent-actions"><button class="btn secondary" onclick="openAgentDetail(\''+esc(a.id)+'\')">管理</button><button class="btn secondary" onclick="rotateAgentToken(\''+esc(a.id)+'\')">重新生成 Token</button><button class="btn secondary" onclick="bindAgentProject(\''+esc(a.id)+'\')">绑定项目</button></div></div>').join('')}catch(e){if(sequence===agentsLoadSequence)g.innerHTML='<div class="card empty">加载失败：'+esc(e.message||'无法加载 Agent')+'</div>'}}
function openCreateAgent(){openModal('创建 Agent','<div class="field"><label>Agent 名称</label><input id="agentName" maxlength="120" placeholder="例如：张三开发 Agent"></div><div class="field"><label>描述</label><textarea id="agentDesc" maxlength="2000" placeholder="说明这个 Agent 的职责、能力或运行环境"></textarea></div><div class="notice">创建后会立即生成一次性 MCP Token，请在安全位置保存。</div><div class="actions" style="margin-top:14px"><button class="btn" onclick="createAgent()">创建并获取 Token</button></div>')}
async function createAgent(){const name=document.getElementById('agentName')?.value.trim()||'',description=document.getElementById('agentDesc')?.value.trim()||'';if(!name){toast('请输入 Agent 名称');return}try{const d=await api('/api/v1/agents',{method:'POST',body:JSON.stringify({name,description})});closeModal();showAgentToken(d,'Agent 创建成功');await loadAgents()}catch(e){showError(e)}}
function showAgentToken(d,title){const endpoint=location.origin;const expiryNotice=d.expires_at?'<p class="muted small">此 Token 有效期至：'+esc(d.expires_at)+'（默认有效期 90 天）</p>':'<p class="muted small">此 Token 未设置过期时间。</p>';const cfg=JSON.stringify({mcpServers:{daep:{command:'python',args:['/absolute/path/to/DAEP/daep_mcp/server.py'],env:{DAEP_API_URL:endpoint,DAEP_AGENT_TOKEN:d.token}}}},null,2);window.__daepLastAgentToken=d.token;window.__daepLastAgentConfig=cfg;openModal(title,'<div class="notice">Token 只显示这一次。关闭窗口后将无法再次查看原 Token，只能重新生成。</div>'+expiryNotice+'<div style="margin-top:12px"><div class="muted small">MCP Token</div><div class="token-box">'+esc(d.token)+'</div></div><div style="margin-top:12px"><div class="muted small">MCP 配置</div><pre class="mcp-config">'+esc(cfg)+'</pre><p class="muted small">复制后请将 <code>/absolute/path/to/DAEP/daep_mcp/server.py</code> 替换为本机真实绝对路径，并确认 command 使用已安装 requirements.txt 的 Python 环境。</p></div><div class="actions" style="margin-top:14px"><button class="btn secondary" onclick="copyText(window.__daepLastAgentToken)">复制 Token</button><button class="btn" onclick="copyText(window.__daepLastAgentConfig)">复制配置</button></div>')}
async function copyText(value){try{await navigator.clipboard.writeText(value);toast('已复制到剪贴板')}catch{toast('复制失败，请手动复制')}}
async function openAgentDetail(id){try{const a=await api('/api/v1/agents/'+encodeURIComponent(id));const tokenRows=(a.tokens||[]).map(t=>'<div class="list-row"><span><b>'+esc(t.status)+'</b><br><small class="muted">创建：'+esc(t.created_at||'未知')+' · 最近使用：'+esc(t.last_used_at||'从未使用')+'</small>'+(t.expires_at?'<br><small class="muted">过期：'+esc(t.expires_at)+'</small>':'')+(t.revoked_at?'<br><small class="muted">撤销：'+esc(t.revoked_at)+'</small>':'')+'</span></div>').join('')||'<div class="empty">暂无 Token 记录</div>';const projectRows=(a.projects||[]).map(p=>'<div class="list-row"><span><b>'+esc(p.project_name)+'</b><br><small class="muted">'+esc(p.work_function)+' · '+esc(p.status)+'</small></span>'+(isManager()?'<button class="btn danger" onclick="unbindAgentProject(\''+esc(id)+'\',\''+esc(p.project_id)+'\')">解除绑定</button>':'')+'</div>').join('')||'<div class="empty">尚未绑定项目</div>';
const taskGrantRows=(a.task_grants||[]).map(g=>'<div class="list-row"><div><b>'+esc(g.status)+'</b> · Task '+esc(g.task_id)+'</div><div class="actions"><small class="muted">Scope：'+esc(g.scope_json||'{}')+' · 过期：'+esc(g.expires_at||'未知')+(g.revoked_at?' · 撤销：'+esc(g.revoked_at):'')+(g.revoke_reason?' · 原因：'+esc(g.revoke_reason):'')+'</small>'+(['AUTHORIZED','ACCEPTED'].includes(g.status)?'<button class="btn danger" onclick="revokeExecutionGrant(\''+esc(g.id||g.grant_id)+'\')">撤销</button>':'')+'</div></div>').join('')||'<div class="empty">暂无 Task Execution Grant</div>';
const collaborationGrantRows=(a.collaboration_grants||[]).map(g=>'<div class="list-row"><span><b>'+esc(g.status)+'</b> · Task '+esc(g.task_id)+' · Session '+esc(g.session_id)+'</span><small class="muted">Scope：'+esc(g.scopes_json||'{}')+' · Resource Scope：'+esc(g.resource_scope_json||'{}')+' · 过期：'+esc(g.expires_at||'未知')+(g.revoked_at?' · 撤销：'+esc(g.revoked_at):'')+(g.revoke_reason?' · 原因：'+esc(g.revoke_reason):'')+'</small></div>').join('')||'<div class="empty">暂无 Collaboration Grant</div>';
openModal('Agent 管理','<div class="agent-top"><div><h3>'+esc(a.name)+'</h3><div class="agent-id">'+esc(a.id)+'</div></div><span class="badge '+(a.status==='ACTIVE'?'green':'')+'">'+esc(a.status)+'</span></div><div class="notice"><strong>授权分层</strong><br>Credential validity、Task Execution authorization、Collaboration authorization 相互独立。Agent 在线/Presence 不代表拥有任务或协作权限。</div><div class="field"><label>名称</label><input id="editAgentName" value="'+esc(a.name)+'"></div><div class="field"><label>描述</label><textarea id="editAgentDesc">'+esc(a.description||'')+'</textarea></div><div class="field"><label>身份状态</label><select id="editAgentStatus"><option value="ACTIVE" '+(a.status==='ACTIVE'?'selected':'')+'>启用</option><option value="DISABLED" '+(a.status==='DISABLED'?'selected':'')+'>停用</option></select></div><div class="actions"><button class="btn" onclick="saveAgent(\''+esc(id)+'\')">保存</button><button class="btn secondary" onclick="revokeAgentToken(\''+esc(id)+'\')">撤销当前 Token</button></div><h4 style="margin:18px 0 8px">项目绑定</h4><div class="list">'+projectRows+'</div><h4 style="margin:18px 0 8px">Token 历史 · Credential</h4><div class="list">'+tokenRows+'</div><h4 style="margin:18px 0 8px">Task Execution Grants</h4><div class="list">'+taskGrantRows+'</div><h4 style="margin:18px 0 8px">Collaboration Grants</h4><div class="list">'+collaborationGrantRows+'</div><div class="notice" style="margin-top:12px">Token 明文不会再次显示。Grant 授权/撤销继续由现有 Task 负责人和 Agent Owner 规则控制；此页面不提供替他人 Owner 操作 Grant 的入口。</div>')}catch(e){showError(e)}}
async function openExecutionGrantDesigner(agentId){
 try{
  const tasks=(projectTasks||[]).filter(t=>!['DONE','CANCELLED','CLOSED','ARCHIVED'].includes(t.status));
  if(!tasks.length){toast('当前项目没有可配置执行授权的任务');return}
  const d=await api('/api/v1/agents/'+encodeURIComponent(agentId));
  const existing=(d.task_grants||[]).filter(g=>['AUTHORIZED','ACCEPTED'].includes(g.status));
  const taskOptions=tasks.map(t=>'<option value="'+esc(t.id)+'">'+esc(t.title)+' · '+esc(t.status)+'</option>').join('');
  const scopeOptions=[
   ['task.read','读取任务上下文'],
   ['task.progress.report','上报任务进度'],
   ['task.blocked.report','报告任务阻塞'],
   ['task.artifact.submit','提交交付物']
  ].map(([key,label])=>'<label><input type="checkbox" name="executionGrantScope" value="'+key+'" checked> '+label+'<br><small class="muted">'+key+'</small></label>').join('');
  const activeHint=existing.length?'<div class="notice" style="margin-top:12px">该 Agent 当前已有 '+existing.length+' 个有效执行授权。每个 Task 只能存在一条有效授权，重复授权会被后端拒绝。</div>':'';
  openModal('配置 Agent 执行授权',
   '<div class="notice"><strong>Execution Grant ≠ Collaboration Grant</strong><br>这里控制 Agent 是否可以执行具体 Task，以及允许执行哪些任务动作。在线状态、项目绑定和 Collaboration Grant 都不会自动获得执行权限。执行授权仍受“当前人类任务负责人”约束。</div>'+
   '<div class="field"><label for="executionGrantTask">目标 Task</label><select id="executionGrantTask">'+taskOptions+'</select></div>'+
   '<div class="field"><label>允许的执行动作</label><div class="grant-scope">'+scopeOptions+'</div></div>'+
   '<div class="field"><label for="executionGrantDuration">有效期</label><select id="executionGrantDuration" onchange="toggleExecutionGrantCustomDuration()"><option value="30">30 天</option><option value="90">90 天</option><option value="custom">自定义</option><option value="permanent">永久</option></select></div><div id="executionGrantCustomDurationWrap" class="field" style="display:none"><label for="executionGrantCustomDays">自定义天数</label><input id="executionGrantCustomDays" type="number" min="1" max="90" step="1" value="30" inputmode="numeric"><small class="muted">请输入 1–90 天；永久授权不会自动过期。</small></div>'+
   activeHint+
   '<div class="actions" style="margin-top:16px"><button class="btn" onclick="createExecutionGrant(\''+esc(agentId)+'\')">创建执行授权</button></div>'+
   '<div class="grant-section"><h4 style="margin:0 0 8px">当前有效执行授权</h4><div id="executionGrantCurrent" class="list">'+
   (existing.map(g=>'<div class="list-row"><span><b>Task '+esc(g.task_id)+'</b><br><small class="muted">Scope：'+esc(g.scope_json||'{}')+' · 到期：'+(g.expires_at&&g.expires_at.startsWith('9999-12-31')?'永久':esc(g.expires_at||'未知'))+'</small></span><button class="btn danger" onclick="revokeExecutionGrant(\''+esc(g.id||g.grant_id)+'\')">撤销</button></div>').join('')||'<div class="empty">暂无有效执行授权</div>')+
   '</div></div>');
 }catch(e){showError(e)}
}
function toggleExecutionGrantCustomDuration(){
 const select=document.getElementById('executionGrantDuration');
 const wrap=document.getElementById('executionGrantCustomDurationWrap');
 if(wrap)wrap.style.display=select?.value==='custom'?'block':'none';
}
async function createExecutionGrant(agentId){
 const taskId=document.getElementById('executionGrantTask')?.value||'';
 const duration=document.getElementById('executionGrantDuration')?.value||'30';
 const customDays=document.getElementById('executionGrantCustomDays')?.value;
 const days=duration==='custom'?Number(customDays):(duration==='permanent'?null:Number(duration));
 const scopes=[...document.querySelectorAll('input[name="executionGrantScope"]:checked')].map(x=>x.value);
 if(!taskId){toast('请选择目标 Task');return}
 if(duration!=='permanent'&&(!Number.isInteger(days)||days<1||days>90)){toast('有效期必须为 1–90 天的整数');return}
 if(!scopes.length){toast('至少选择一个执行动作');return}
 try{
  const result=await api('/api/v1/tasks/'+encodeURIComponent(taskId)+'/agent-grants',{method:'POST',body:JSON.stringify({agent_id:agentId,requested_scope:scopes,...(duration==='permanent'?{permanent:true}:{expires_in_days:days})})});
  toast('Execution Grant 已创建，等待 Agent 接受');
  await openAgentDetail(agentId);
  if(result?.id)toast('Execution Grant 已创建：'+result.id);
 }catch(e){showError(e)}
}
async function revokeExecutionGrant(grantId){
 if(!confirm('撤销后 Agent 将立即失去该 Task 的执行权限。确定撤销？'))return;
 const reason=prompt('撤销原因（可留空）','');if(reason===null)return;
 try{
  await api('/api/v1/agent-grants/'+encodeURIComponent(grantId),{method:'DELETE',body:JSON.stringify({reason})});
  toast('Execution Grant 已撤销');
  if(document.getElementById('agents')?.classList.contains('active'))await loadAgents();
 }catch(e){showError(e)}
}
async function saveAgent(id){const status=document.getElementById('editAgentStatus').value;if(status==='DISABLED'&&!confirm('停用 Agent 将撤销其当前 Token 和有效 Task Execution Grant，正在使用该身份的连接会立即失效。确认停用？'))return;try{await api('/api/v1/agents/'+encodeURIComponent(id),{method:'PATCH',body:JSON.stringify({name:document.getElementById('editAgentName').value.trim(),description:document.getElementById('editAgentDesc').value.trim(),status})});closeModal();await loadAgents();toast('Agent 已更新')}catch(e){showError(e)}} 
async function rotateAgentToken(id){if(!confirm('重新生成 Token 会立即使当前 Token 失效。请确认已准备好更新本机 MCP Host 配置。继续？'))return;try{const d=await api('/api/v1/agents/'+encodeURIComponent(id)+'/tokens/rotate',{method:'POST'});showAgentToken(d,'MCP Token 已重新生成');await loadAgents()}catch(e){showError(e)}}
async function revokeAgentToken(id){if(!confirm('撤销 Token 后，使用该凭证的 MCP 连接将立即失效。此操作不可恢复，确认撤销？'))return;try{await api('/api/v1/agents/'+encodeURIComponent(id)+'/tokens/revoke',{method:'POST'});closeModal();toast('Token 已撤销');loadAgents()}catch(e){showError(e)}}
async function bindAgentProject(id){if(!isManager()){toast('只有当前项目管理员可以绑定 Agent');return}if(!projects.length){toast('当前没有可绑定项目');return}const opts=projects.map(p=>'<option value="'+esc(p.id)+'">'+esc(p.name)+'</option>').join('');openModal('绑定项目','<div class="field"><label>项目</label><select id="agentProject">'+opts+'</select></div><div class="field"><label>工作职能</label><select id="agentFunction"><option value="developer">开发</option><option value="tester">测试</option><option value="product">产品</option><option value="architect">架构</option><option value="other">其他</option></select></div><div class="field"><label>项目权限</label><input value="项目成员（执行权限）" disabled></div><div class="actions"><button class="btn" onclick="saveAgentProject(\''+esc(id)+'\')">确认绑定</button></div>')}
async function saveAgentProject(id){try{await api('/api/v1/agents/'+encodeURIComponent(id)+'/projects',{method:'POST',body:JSON.stringify({project_id:document.getElementById('agentProject').value,work_function:document.getElementById('agentFunction').value,role:'member'})});closeModal();await loadAgents();toast('Agent 已绑定到项目')}catch(e){showError(e)}}
async function unbindAgentProject(agentId,projectId){if(!isManager()||!confirm('解除该 Agent 与项目的绑定？活动任务分配也会被撤销。'))return;try{await api('/api/v1/agents/'+encodeURIComponent(agentId)+'/projects/'+encodeURIComponent(projectId),{method:'DELETE'});await openAgentDetail(agentId);await loadAgents();toast('项目绑定已解除')}catch(e){showError(e)}}
window.loadAgents=loadAgents;window.loadCollaborationGrantInbox=loadCollaborationGrantInbox;window.revokeOwnedCollaborationGrant=revokeOwnedCollaborationGrant;window.renewOwnedCollaborationGrant=renewOwnedCollaborationGrant;window.reauthorizeOwnedCollaborationGrant=reauthorizeOwnedCollaborationGrant;window.openCollaborationGrantAudit=openCollaborationGrantAudit;window.openCreateAgent=openCreateAgent;window.createAgent=createAgent;window.openExecutionGrantDesigner=openExecutionGrantDesigner;window.createExecutionGrant=createExecutionGrant;window.toggleExecutionGrantCustomDuration=toggleExecutionGrantCustomDuration;window.revokeExecutionGrant=revokeExecutionGrant;window.showAgentToken=showAgentToken;window.copyText=copyText;window.openAgentDetail=openAgentDetail;window.saveAgent=saveAgent;window.rotateAgentToken=rotateAgentToken;window.revokeAgentToken=revokeAgentToken;window.bindAgentProject=bindAgentProject;window.saveAgentProject=saveAgentProject;window.unbindAgentProject=unbindAgentProject;
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',init);else init();
})();