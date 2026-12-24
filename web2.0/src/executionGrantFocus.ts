// One-shot focus request, scoped to the selected owned Agent and login epoch.
let target:{agentId:string;session:number}|null=null;
export function requestAgentGrantFocus(agentId:string,session:number){target={agentId,session};}
export function clearAgentGrantFocus(){target=null;}
export function consumeAgentGrantFocus(agentId:string,session:number){
  const matches=target?.agentId===agentId&&target.session===session;
  target=null;return matches;
}
