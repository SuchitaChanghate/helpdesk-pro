const $ = id => document.getElementById(id);
const form = $("ticket-form"), filters = $("filters"), dialog = $("editor");
const pageSize = 20;
let page = 0, total = 0, editing = null, user = null, registering = false;
const transitions = {"Open":["Assigned"],"Assigned":["Open","In Progress"],"In Progress":["Assigned","Resolved"],"Resolved":["In Progress","Closed"],"Closed":["Open"]};

async function request(path, options = {}) {
  const response = await fetch(path, {...options, headers: {"Content-Type":"application/json","X-Helpdesk-Request":"1", ...options.headers}});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = Array.isArray(data.detail) ? data.detail.map(x => x.loc.slice(1).join(".") + ": " + x.msg).join("; ") : data.detail;
    if(response.status === 401 && user && !path.includes("/auth/login")) showAuth("Session expired. Sign in again.");
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}
const post = (path, payload) => request(path, {method:"POST",body:JSON.stringify(payload)});
function notify(message, error=false) { $("notice").textContent=message; $("notice").className=error?"error":""; }
function date(value) { return value ? new Date(value).toLocaleString() : "—"; }
function badge(value) { const node=document.createElement("span"); node.className="badge "+value.toLowerCase().replaceAll(" ","-"); node.textContent=value; return node; }
function cell(row,value) {const c=row.insertCell(); if(value instanceof Node)c.appendChild(value);else c.textContent=value;return c;}

function showAuth(message="") {
  user=null;
  if(dialog.open)dialog.close();
  $("workspace").hidden=true; $("auth-screen").hidden=false;
  $("auth-message").textContent=message;
}
function setupWorkspace(account) {
  user=account; page=0; filters.reset(); notify("");
  $("auth-screen").hidden=true; $("workspace").hidden=false;
  $("user-name").textContent=user.name; $("user-role").textContent=user.role;
  $("nav-users").hidden=user.role!=="admin"; $("archive-filter").hidden=user.role!=="admin";
  $("scope-text").textContent=({admin:"Manage all requests, assignments and service levels.",engineer:"Track your assigned tickets and requests.",employee:"Create and track your own IT requests."})[user.role];
  showTickets();
}
function setAuthMode(value) {
  registering=value; $("name-label").hidden=!value;
  $("auth-form").elements.name.required=value;
  $("auth-form").elements.password.minLength=value?12:1;
  $("auth-form").elements.password.autocomplete=value?"new-password":"current-password";
  $("auth-title").textContent=value?"Create your employee account":"Sign in to your workspace";
  $("auth-form").querySelector("button[type=submit]").textContent=value?"Create account":"Sign in";
  $("toggle-auth").textContent=value?"Already registered? Sign in":"Create an employee account";
  $("auth-message").textContent="";
}
$("toggle-auth").onclick=()=>setAuthMode(!registering);
$("auth-form").onsubmit=async e=>{
  e.preventDefault(); const button=e.target.querySelector("button[type=submit]");
  const data=Object.fromEntries(new FormData(e.target));button.disabled=true;
  try {
    if(registering) await post("/api/auth/register", data);
    const account=await post("/api/auth/login",{email:data.email,password:data.password});
    e.target.reset();setAuthMode(false);setupWorkspace(account);
  } catch(err){$("auth-message").textContent=err.message;} finally{button.disabled=false;}
};
$("logout").onclick=async()=>{try{await post("/api/auth/logout",{});showAuth();}catch(e){notify(e.message,true);}};

function renderTickets(items) {
  const body=$("ticket-rows");body.replaceChildren();$("empty").hidden=items.length>0;
  for(const ticket of items){
    const row=body.insertRow();
    cell(row,"#"+ticket.id);cell(row,ticket.title);cell(row,ticket.employee);cell(row,badge(ticket.priority));
    cell(row,badge(ticket.status));cell(row,ticket.assignee||"Unassigned");
    const overdue=!["Resolved","Closed"].includes(ticket.status)&&new Date(ticket.due_at)<new Date();
    const deadline=cell(row,date(ticket.due_at)); if(overdue&&!ticket.archived)deadline.className="sla-overdue";
    const manage=document.createElement("button");manage.textContent=ticket.archived?"View":"Manage";manage.onclick=()=>openEditor(ticket.id);cell(row,manage);
  }
}
async function load() {
  if(!user)return;
  try{
    const query=new URLSearchParams({limit:pageSize,offset:page*pageSize});
    for(const [key,value] of new FormData(filters))if(value.trim())query.set(key,value.trim());
    const [data,summary]=await Promise.all([request("/api/tickets?"+query),request("/api/summary")]);
    total=data.total;if(page>0&&page*pageSize>=total){page--;return load();}
    renderTickets(data.items);
    for(const key of ["total","open","active","resolved","critical","overdue"])$(key).textContent=summary[key];
    $("count").textContent=`${total} matching ticket${total===1?"":"s"}`;
    $("page").textContent=`Page ${page+1} of ${Math.max(1,Math.ceil(total/pageSize))}`;
    $("previous").disabled=page===0;$("next").disabled=(page+1)*pageSize>=total;
  }catch(err){notify(err.message,true);}
}
function showTickets(){ $("ticket-screen").hidden=false;$("user-screen").hidden=true;$("nav-tickets").classList.add("selected");$("nav-users").classList.remove("selected");load(); }
async function showUsers(){
  $("ticket-screen").hidden=true;$("user-screen").hidden=false;$("nav-tickets").classList.remove("selected");$("nav-users").classList.add("selected");
  try{const users=await request("/api/users"), rows=$("user-rows");rows.replaceChildren();
    for(const member of users){const row=rows.insertRow();cell(row,member.name);cell(row,member.email);cell(row,badge(member.role));}
  }catch(e){$("user-message").textContent=e.message;}
}
$("nav-tickets").onclick=showTickets;$("nav-users").onclick=showUsers;
$("user-form").onsubmit=async e=>{e.preventDefault();const button=e.target.querySelector("button");button.disabled=true;try{
  await post("/api/users",Object.fromEntries(new FormData(e.target))); e.target.reset();$("user-message").textContent="Account created.";await showUsers();
}catch(err){$("user-message").textContent=err.message;}finally{button.disabled=false;}};

function renderTimeline(element, items, authorKey, bodyKey){
  element.replaceChildren();
  if(!items.length){const p=document.createElement("p");p.className="muted";p.textContent="Nothing here yet.";element.appendChild(p);return;}
  for(const item of items){const wrapper=document.createElement("article");wrapper.className="activity-item";
    const heading=document.createElement("strong");heading.textContent=item[authorKey]+(item.action?" · "+item.action:"");
    const timestamp=document.createElement("small");timestamp.textContent=date(item.created_at);
    const content=document.createElement("p");content.textContent=item[bodyKey];wrapper.append(heading,timestamp,content);element.appendChild(wrapper);}
}
function hasUnsavedChanges() {
  if (!editing) return false;
  for (const key of ["title","description","priority"]) {
    if (!form.elements[key].disabled && form.elements[key].value !== editing[key]) return true;
  }
  if (!$("status-label").hidden && form.elements.status.value !== editing.status) return true;
  if (!$("assignee-label").hidden && (Number(form.elements.assignee_id.value)||null) !== editing.assignee_id) return true;
  return false;
}
async function refreshDiscussion(id) {
  const [comments,activity]=await Promise.all([request(`/api/tickets/${id}/comments`),request(`/api/tickets/${id}/activity`)]);
  renderTimeline($("comments"),comments,"author","body");renderTimeline($("activity"),activity,"actor","detail");
}
async function openEditor(id=null){
  form.reset();editing=null;$("form-message").textContent="";
  $("editor-title").textContent=id?"Ticket #"+id:"Create ticket";
  $("edit-only").hidden=!id;$("discussion").hidden=!id;$("archive-ticket").hidden=true;
  $("assignee-label").hidden=true;$("status-label").hidden=true;$("save").hidden=false;
  for(const name of ["title","description","priority"])form.elements[name].disabled=false;
  try{
    if(id){
      editing=await request("/api/tickets/"+id);
      const t=editing, isAdmin=user.role==="admin", own=t.created_by===user.id, assigned=user.role==="engineer"&&t.assignee_id===user.id;
      const canEdit=!t.archived&&(isAdmin||(own&&t.status==="Open"));
      const canStatus=!t.archived&&(isAdmin||assigned||(own&&["Resolved","Closed"].includes(t.status)));
      for(const name of ["title","description","priority"]){form.elements[name].value=t[name];form.elements[name].disabled=!canEdit;}
      $("assignee-label").hidden=!(isAdmin&&!t.archived);
      if(isAdmin&&!t.archived){
        const select=form.elements.assignee_id;select.replaceChildren(new Option("Unassigned",""));
        for(const item of await request("/api/users?role=engineer"))select.add(new Option(item.name,item.id));
        select.value=t.assignee_id||"";
      }
      $("status-label").hidden=!canStatus;
      let allowed=transitions[t.status]||[];
      if(!isAdmin&&!assigned)allowed=t.status==="Resolved"?["Closed"]:t.status==="Closed"?["Open"]:[];
      form.elements.status.replaceChildren(new Option(t.status,t.status),...allowed.map(s=>new Option(s,s)));
      $("archive-ticket").hidden=!(isAdmin&&!t.archived);
      $("save").hidden=!(canEdit||canStatus||(isAdmin&&!t.archived));
      $("comment-form").hidden=t.archived;
      await refreshDiscussion(id);
    }
    dialog.showModal();
  }catch(e){notify(e.message,true);}
}
form.onsubmit=async event=>{
  event.preventDefault();const payload={};
  for(const key of ["title","description","priority"])if(!form.elements[key].disabled)payload[key]=form.elements[key].value;
  $("save").disabled=true;
  try{
    if(editing){
      for(const key of ["title","description","priority"])if(payload[key]===editing[key])delete payload[key];
      if(!$("status-label").hidden&&form.elements.status.value!==editing.status)payload.status=form.elements.status.value;
      if(!$("assignee-label").hidden){const v=Number(form.elements.assignee_id.value)||null;if(v!==editing.assignee_id)payload.assignee_id=v;}
      if(Object.keys(payload).length){
        payload.version=editing.version;
        await request("/api/tickets/"+editing.id,{method:"PATCH",body:JSON.stringify(payload)});
      }
      notify("Ticket updated.");
    }else{await post("/api/tickets",payload);notify("Ticket created.");page=0;}
    dialog.close();await load();
  }catch(err){$("form-message").textContent=err.message;}finally{$("save").disabled=false;}
};
$("comment-form").onsubmit=async e=>{
  e.preventDefault();
  if(hasUnsavedChanges()){ $("form-message").textContent="Save ticket changes before posting a comment."; return; }
  const button=e.target.querySelector("button");button.disabled=true;
  try{await post(`/api/tickets/${editing.id}/comments`,Object.fromEntries(new FormData(e.target)));
    e.target.reset();
    const id=editing.id;
    dialog.close();
    await openEditor(id);
    await load();
  }catch(err){$("form-message").textContent=err.message;}finally{button.disabled=false;}
};
$("archive-ticket").onclick=async()=>{
  if(!editing||!confirm(`Archive ticket #${editing.id}? Its history will be retained.`))return;
  try{await request("/api/tickets/"+editing.id,{method:"DELETE"});dialog.close();notify("Ticket archived.");load();}
  catch(err){$("form-message").textContent=err.message;}
};
$("new-ticket").onclick=()=>openEditor();$("close-dialog").onclick=()=>dialog.close();
filters.onsubmit=e=>{e.preventDefault();page=0;notify("");load();};
$("reset-filters").onclick=()=>{filters.reset();page=0;notify("");load();};
$("previous").onclick=()=>{if(page>0){page--;load();}};
$("next").onclick=()=>{if((page+1)*pageSize<total){page++;load();}};
request("/api/auth/me").then(setupWorkspace).catch(()=>showAuth());
