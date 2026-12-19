const $ = id => document.getElementById(id);
const form = $("ticket-form"), filters = $("filters"), dialog = $("editor");
const pageSize = 20;
let page = 0, total = 0, editing = null, user = null, registering = false;
let inboxPage = 0, inboxTotal = 0, badgeBusy = false, inboxRequest = 0;
let engineerSkills=[], triageData=null, recommendationRequest=0;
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
  resetChat();
  user=null; inboxRequest++; $("notification-items").replaceChildren(); $("unread-badge").hidden=true;
  if(dialog.open)dialog.close();
  $("workspace").hidden=true; $("auth-screen").hidden=false;
  $("auth-message").textContent=message;
}
function setupWorkspace(account) {
  user=account; page=0; inboxPage=0; $("unread-only").checked=false; filters.reset(); notify(""); refreshBadge();
  $("auth-screen").hidden=true; $("workspace").hidden=false;
  $("user-name").textContent=user.name; $("user-role").textContent=user.role;
  $("nav-reports").hidden=user.role!=="admin";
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
    cell(row,"#"+ticket.id);cell(row,ticket.title);cell(row,ticket.employee);cell(row,ticket.category);cell(row,badge(ticket.priority));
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
function selectScreen(name) {
  for(const [key, screen] of [["assistant","assistant-screen"],["reports","report-screen"],["tickets","ticket-screen"],["users","user-screen"],["notifications","notification-screen"]]){
    $(screen).hidden=key!==name; $("nav-"+key).classList.toggle("selected",key===name);
  }
}
function showTickets(){ selectScreen("tickets"); load(); }
function renderSkillEditor(preferredId=null) {
  const select=$("skill-engineer"), previous=preferredId||select.value;
  select.replaceChildren(...engineerSkills.map(member=>new Option(member.name,member.id)));
  if(previous&&engineerSkills.some(member=>String(member.id)===String(previous)))select.value=previous;
  updateSkillChecks();
}
function updateSkillChecks(){
  const member=engineerSkills.find(item=>String(item.id)===$("skill-engineer").value);
  $("skill-engineer").disabled=!member;$("save-skills").disabled=!member;
  for(const check of $("skills-form").querySelectorAll("input[name=skills]")){
    check.checked=Boolean(member?.skills.includes(check.value));check.disabled=!member;
  }
  $("skill-workload").textContent=member?`${member.active_tickets} active ticket(s)`:"Create an engineer account first.";
}
$("skill-engineer").onchange=()=>{$("skill-message").textContent="";updateSkillChecks();};
$("skills-form").onsubmit=async e=>{
  e.preventDefault();const engineerId=Number($("skill-engineer").value);
  if(!engineerId)return;
  $("save-skills").disabled=true;
  try{
    const chosen=[...$("skills-form").querySelectorAll("input[name=skills]:checked")].map(el=>el.value);
    await request(`/api/engineers/${engineerId}/skills`,{method:"PUT",body:JSON.stringify({skills:chosen})});
    $("skill-message").textContent="Engineer skills saved.";await showUsers(engineerId);
  }catch(err){$("skill-message").textContent=err.message;}finally{$("save-skills").disabled=false;}
};
async function showUsers(preferredId=null){
  selectScreen("users");
  try{const [users,profiles]=await Promise.all([request("/api/users"),request("/api/engineers/skills")]);
    engineerSkills=profiles;
    const rows=$("user-rows");rows.replaceChildren();
    for(const member of users){
      const row=rows.insertRow(), profile=profiles.find(item=>item.id===member.id);
      cell(row,member.name);cell(row,member.email);cell(row,badge(member.role));
      cell(row,profile?(profile.skills.join(", ")||"Not configured"):"—");
    }
    renderSkillEditor(preferredId);
  }catch(e){$("user-message").textContent=e.message;}
}
$("nav-tickets").onclick=showTickets;$("nav-users").onclick=()=>showUsers();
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
function fileSize(bytes) {
  if(bytes<1024)return bytes+" B";
  if(bytes<1024*1024)return (bytes/1024).toFixed(1)+" KB";
  return (bytes/(1024*1024)).toFixed(1)+" MB";
}
function renderAttachments(items){
  const list=$("attachments");list.replaceChildren();
  $("attachment-usage").textContent=`${items.length}/10 files · ${fileSize(items.reduce((sum,item)=>sum+item.size_bytes,0))} / 25 MB`;
  if(!items.length){const empty=document.createElement("p");empty.className="muted";empty.textContent="No attachments yet.";list.append(empty);}
  for(const item of items){
    const row=document.createElement("div");row.className="attachment-row";
    const type=document.createElement("span");type.className="file-icon";type.textContent=item.filename.split(".").pop().toUpperCase();
    const copy=document.createElement("div");copy.className="attachment-copy";
    const name=document.createElement("strong");name.textContent=item.filename;
    const info=document.createElement("small");info.textContent=`${fileSize(item.size_bytes)} · ${item.uploader} · ${date(item.created_at)}`;
    copy.append(name,info);
    const actions=document.createElement("div");actions.className="attachment-actions";
    const download=document.createElement("a");download.className="attachment-link";
    download.href=`/api/tickets/${item.ticket_id}/attachments/${item.id}/download`;download.download=item.filename;download.textContent="Download";
    actions.append(download);
    if(!editing.archived&&(user.role==="admin"||item.uploaded_by===user.id)){
      const remove=document.createElement("button");remove.type="button";remove.className="danger";remove.textContent="Remove";
      remove.onclick=async()=>{
        if(hasUnsavedChanges()){ $("attachment-message").textContent="Save your ticket changes before removing a file.";return; }
        if(!confirm("Remove "+item.filename+"? Its activity history will remain."))return;
        const ticketId=editing.id, account=user;remove.disabled=true;
        try{await request(`/api/tickets/${ticketId}/attachments/${item.id}`,{method:"DELETE"});
          if(user===account&&editing?.id===ticketId&&dialog.open){dialog.close();await openEditor(ticketId);$("attachment-message").textContent="Attachment removed.";}
          await load();
        }catch(e){$("attachment-message").textContent=e.message;}finally{remove.disabled=false;}
      };
      actions.append(remove);
    }
    row.append(type,copy,actions);list.append(row);
  }
}
function renderRecommendations(data){
  const select=$("triage-form").elements.assignee_id;
  select.replaceChildren(new Option("Keep current assignment",""),
    ...data.recommendations.map(item=>new Option(`${item.name} · ${item.active_tickets} active ticket(s)`,item.id)));
  const active=["Open","Assigned","In Progress"].includes(editing.status);
  $("recommendation-label").hidden=!active;
  $("recommendation-note").textContent=!active?"Assignments are available for active tickets only.":
    data.recommendations.length?`Matched ${data.ranking_category} skills, ranked by active ticket count.`:
      `No engineer has the ${data.ranking_category} skill configured. You can assign manually in the ticket form.`;
}
function renderTriage(data){
  triageData=data;
  $("current-category").textContent=data.category;
  $("predicted-category").textContent=data.predicted_category;
  $("suggested-priority").textContent=data.suggested_priority;
  $("model-score").textContent=`Raw model score: ${Math.round(data.model_score*100)}% (not calibrated)`;
  $("category-reason").textContent=data.category_reason;
  $("priority-reason").textContent=data.priority_reason;
  const state=$("triage-state");state.textContent=data.triage_reviewed_at?"Reviewed":"Review pending";
  state.classList.toggle("reviewed",Boolean(data.triage_reviewed_at));
  $("triage-form").hidden=user.role!=="admin"||editing.archived;
  if(!$("triage-form").hidden){
    $("triage-form").elements.category.value=data.triage_reviewed_at?data.category:data.predicted_category;
    $("triage-form").elements.priority.value=editing.priority;
    renderRecommendations(data);
  }
}
$("triage-form").elements.category.onchange=async()=>{
  const id=editing?.id, sequence=++recommendationRequest, category=$("triage-form").elements.category.value;
  if(!id)return;
  const input=$("triage-form").elements.assignee_id;
  input.disabled=true;input.replaceChildren(new Option("Keep current assignment",""));$("recommendation-note").textContent="Matching engineer skills…";
  try{
    const data=await request(`/api/tickets/${id}/triage?category=${encodeURIComponent(category)}`);
    if(sequence===recommendationRequest&&editing?.id===id)renderRecommendations(data);
  }catch(err){if(sequence===recommendationRequest)$("triage-message").textContent=err.message;}
  finally{if(sequence===recommendationRequest)input.disabled=false;}
};
$("use-suggested-priority").onclick=()=>{if(triageData)$("triage-form").elements.priority.value=triageData.suggested_priority;};
$("triage-form").onsubmit=async e=>{
  e.preventDefault();
  if(!editing||user.role!=="admin")return;
  if(hasUnsavedChanges()){$("triage-message").textContent="Save ticket edits before confirming triage.";return;}
  const data=e.target.elements, id=editing.id, button=e.target.querySelector("button[type=submit]");
  const payload={version:editing.version,category:data.category.value};
  if(data.priority.value!==editing.priority)payload.priority=data.priority.value;
  if(data.assignee_id.value&&!$("recommendation-label").hidden)payload.assignee_id=Number(data.assignee_id.value);
  button.disabled=true;
  try{
    await post(`/api/tickets/${id}/triage/review`,payload);
    dialog.close();await openEditor(id);$("triage-message").textContent="Triage reviewed.";await load();
  }catch(err){$("triage-message").textContent=err.message;}finally{button.disabled=false;}
};
async function refreshDiscussion(id) {
  const [comments,activity,attachments,triage]=await Promise.all([request(`/api/tickets/${id}/comments`),request(`/api/tickets/${id}/activity`),request(`/api/tickets/${id}/attachments`),request(`/api/tickets/${id}/triage`)]);
  renderTimeline($("comments"),comments,"author","body");renderTimeline($("activity"),activity,"actor","detail");renderAttachments(attachments);renderTriage(triage);
}
async function openEditor(id=null){
  form.reset();editing=null;triageData=null;recommendationRequest++;$("triage-form").elements.assignee_id.disabled=false;$("triage-message").textContent="";$("form-message").textContent="";$("attachment-form").reset();$("attachment-message").textContent="";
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
      $("comment-form").hidden=t.archived;$("attachment-form").hidden=t.archived;
      await refreshDiscussion(id);
    }
    dialog.showModal();
  }catch(e){if(!$("notification-screen").hidden)$("notification-message").textContent=e.message;else notify(e.message,true);}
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
    }else{await post("/api/tickets",payload);notify("Ticket created.");page=0;selectScreen("tickets");}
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
$("attachment-form").onsubmit=async e=>{
  e.preventDefault();
  if(!editing||editing.archived)return;
  if(hasUnsavedChanges()){ $("attachment-message").textContent="Save your ticket changes before uploading a file.";return; }
  const file=$("attachment-file").files[0];
  if(!file)return;
  if(file.size>5*1024*1024){ $("attachment-message").textContent="Each file must be 5 MB or smaller.";return; }
  const id=editing.id, account=user, button=e.target.querySelector("button");
  button.disabled=true;$("attachment-message").textContent="Uploading…";
  try{
    await request(`/api/tickets/${id}/attachments?filename=${encodeURIComponent(file.name)}`,
                  {method:"POST",headers:{"Content-Type":"application/octet-stream"},body:file});
    if(user===account&&editing?.id===id&&dialog.open){dialog.close();await openEditor(id);$("attachment-message").textContent="Attachment uploaded.";}
    await load();
  }catch(err){$("attachment-message").textContent=err.message;}finally{button.disabled=false;}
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
function setBadge(count) {
  $("unread-badge").textContent=count>99?"99+":String(count);
  $("unread-badge").hidden=count===0;
}
async function refreshBadge() {
  if(!user||badgeBusy)return;
  badgeBusy=true;const account=user;
  try{const data=await request("/api/notifications?limit=1");if(user===account)setBadge(data.unread);}
  catch(e){/* A transient polling failure should not interrupt ticket editing. */}
  finally{badgeBusy=false;}
}
function noticeItem(item) {
  const row=document.createElement("article");row.className="notice-row"+(item.read_at?"":" unread");
  const dot=document.createElement("span");dot.className="notice-dot";dot.setAttribute("aria-hidden","true");
  const copy=document.createElement("div");copy.className="notice-copy";
  const message=document.createElement("strong");message.textContent=item.message;
  const time=document.createElement("small");time.textContent=date(item.created_at)+(item.read_at?" · Read":" · Unread");
  copy.append(message,time);
  const actions=document.createElement("div");actions.className="notice-actions";
  const view=document.createElement("button");view.textContent="View ticket";
  view.onclick=async()=>{try{
    if(!item.read_at)await post("/api/notifications/"+item.id+"/read",{});
    await loadInbox();await openEditor(item.ticket_id);
  }catch(e){$("notification-message").textContent=e.message;}};
  actions.appendChild(view);
  if(!item.read_at){
    const read=document.createElement("button");read.textContent="Mark read";read.onclick=async()=>{read.disabled=true;try{
      await post("/api/notifications/"+item.id+"/read",{});await loadInbox();
    }catch(e){$("notification-message").textContent=e.message;}finally{read.disabled=false;}};
    actions.appendChild(read);
  }
  row.append(dot,copy,actions);return row;
}
async function loadInbox(){
  const account=user, requestId=++inboxRequest;
  try{
    const params=new URLSearchParams({limit:pageSize,offset:inboxPage*pageSize,unread:$("unread-only").checked});
    const data=await request("/api/notifications?"+params);
    if(account!==user||requestId!==inboxRequest)return;
    inboxTotal=data.total;
    if(inboxPage>0&&inboxPage*pageSize>=inboxTotal){inboxPage--;return loadInbox();}
    $("notification-count").textContent="Inbox · "+data.unread+" unread";setBadge(data.unread);
    const items=$("notification-items");items.replaceChildren();
    if(!data.items.length){const empty=document.createElement("p");empty.className="empty-inbox";empty.textContent="You're all caught up.";items.append(empty);}
    else for(const item of data.items)items.appendChild(noticeItem(item));
    $("inbox-page").textContent=`Page ${inboxPage+1} of ${Math.max(1,Math.ceil(inboxTotal/pageSize))}`;
    $("inbox-previous").disabled=inboxPage===0;$("inbox-next").disabled=(inboxPage+1)*pageSize>=inboxTotal;
    $("read-all").disabled=data.unread===0;
  }catch(e){if(account===user)$("notification-message").textContent=e.message;}
}
$("nav-notifications").onclick=()=>{selectScreen("notifications");$("notification-message").textContent="";inboxPage=0;loadInbox();};
$("refresh-notifications").onclick=()=>{$("notification-message").textContent="";loadInbox();};
$("unread-only").onchange=()=>{inboxPage=0;loadInbox();};
$("inbox-previous").onclick=()=>{if(inboxPage>0){inboxPage--;loadInbox();}};
$("inbox-next").onclick=()=>{if((inboxPage+1)*pageSize<inboxTotal){inboxPage++;loadInbox();}};
$("read-all").onclick=async()=>{try{await post("/api/notifications/read-all",{});inboxPage=0;await loadInbox();}catch(e){$("notification-message").textContent=e.message;}};
setInterval(refreshBadge,20000);
request("/api/auth/me").then(setupWorkspace).catch(()=>showAuth());

const reportFilters = $("report-filters");
reportFilters.elements.category.replaceChildren(
  ...Array.from(filters.elements.category.options, option => option.cloneNode(true))
);
let reportRequest = 0;
$("nav-reports").onclick = () => {selectScreen("reports"); loadReport();};
reportFilters.onchange = loadReport;
reportFilters.onsubmit = event => {event.preventDefault(); loadReport();};

async function loadReport(){
  const seq = ++reportRequest, account = user;
  const params = new URLSearchParams(new FormData(reportFilters));
  if (!params.get("category")) params.delete("category");
  $("report-results").hidden = $("downloads").hidden = true;
  $("report-message").textContent = "Loading report…";
  try {
    const report = await request("/api/reports?" + params);
    if (seq !== reportRequest || account !== user) return;
    const stats = report.stats;
    $("report-message").textContent = stats.total ?
      "Updated " + date(report.as_of) : "No tickets match this period and category.";
    if (!stats.total) return;
    for (const kind of ["csv","xlsx"]) {
      $(kind+"-export").href = "/api/reports?" + params + "&format=" + kind;
    }
    const metrics = $("report-metrics");
    metrics.replaceChildren();
    for (const [label,value,note] of [
      ["Tickets created",stats.total,stats.resolved+" resolved or closed"],
      ["Active",stats.active,"Includes unassigned requests"],
      ["Overdue",stats.overdue,"Active tickets past deadline"],
      ["Resolution SLA",stats.sla_percent === null ? "—" : stats.sla_percent+"%",
       stats.met+" met · "+stats.missed+" missed · "+stats.unknown+" unknown"]
    ]){
      const card=document.createElement("article");
      for (const [tag,content] of [["span",label],["strong",value],["small",note]]){
        const el=document.createElement(tag);el.textContent=content;card.append(el);
      }
      metrics.append(card);
    }
    const daily=$("daily-bars"), peak=Math.max(...Object.values(report.daily),1);
    daily.replaceChildren();
    for (const [day,count] of Object.entries(report.daily)){
      const bar=document.createElement("div");
      bar.title=day+" · "+count+" created";
      bar.setAttribute("role","img");bar.setAttribute("aria-label",bar.title);
      bar.style.height=count ? Math.max(2,100*count/peak)+"%" : "0%";
      daily.append(bar);
    }
    $("first-date").textContent=report.start;
    $("last-date").textContent=report.as_of.slice(0,10);
    const categories=$("category-bars");categories.replaceChildren();
    for (const [label,count] of Object.entries(report.categories)){
      const meter=document.createElement("progress");
      meter.max=stats.total;meter.value=count;meter.setAttribute("aria-label",label);
      categories.append(label,meter,String(count));
    }
    const body=$("engineer-report");body.replaceChildren();
    for (const person of report.engineers){
      const row=body.insertRow();
      for (const key of ["name","active","overdue","resolved","met","missed"]) cell(row,person[key]);
    }
    if(!report.engineers.length) cell(body.insertRow(),"No assigned engineers in this selection.").colSpan=6;
    $("report-results").hidden = $("downloads").hidden = false;
  } catch(error){
    if(seq===reportRequest) $("report-message").textContent=error.message;
  }
}

let chatTurn = 0;
function resetChat(){
  chatTurn++;
  $("chat-log").replaceChildren();
  $("chat-form").reset();
  $("chat-status").textContent="";
  $("chat-send").disabled=false;
  $("chat-prompts").hidden=false;
}
$("nav-assistant").onclick=()=>{selectScreen("assistant");$("chat-question").focus();};
$("clear-chat").onclick=resetChat;
for(const prompt of $("chat-prompts").querySelectorAll("button")){
  prompt.onclick=()=>{
    $("chat-question").value=prompt.textContent;
    $("chat-form").requestSubmit();
  };
}
function bubble(label, text, mine=false){
  const log=$("chat-log"), entry=document.createElement("article");
  const heading=document.createElement("strong"), body=document.createElement("p");
  entry.className=mine?"chat-mine":"chat-answer";
  heading.textContent=label;body.textContent=text;
  entry.append(heading,body);log.append(entry);
  while(log.children.length>20)log.firstElementChild.remove();
  log.scrollTop=log.scrollHeight;
  return entry;
}
$("chat-form").onsubmit=async event=>{
  event.preventDefault();
  const question=$("chat-question").value.trim(), account=user;
  if(!question || !account || $("chat-send").disabled)return;
  const turn=++chatTurn;
  $("chat-question").value="";
  $("chat-send").disabled=true;
  $("chat-prompts").hidden=true;
  bubble("You",question,true);
  $("chat-status").textContent="Checking support guides…";
  try{
    const result=await post("/api/assistant",{question});
    if(turn!==chatTurn || user!==account)return;
    $("chat-status").textContent="";
    const labels={generated:"AI response · Verify against the source",article:"Support guide",
      fallback:"AI unavailable · Showing the guide",unmatched:"No clear match"};
    const reply=bubble(labels[result.mode],result.answer);
    if(result.source){
      const source=document.createElement("details"), title=document.createElement("summary");
      title.textContent="Source · "+result.source.title;
      const body=document.createElement("p");body.textContent=result.source.body;
      source.append(title,body);reply.append(source);
    }
    const draft=document.createElement("button");
    draft.textContent="Draft ticket";
    draft.onclick=async()=>{
      if(user!==account || dialog.open)return;
      await openEditor();
      if(dialog.open && user===account && !editing){
        form.elements.title.value=question.slice(0,120);
        form.elements.description.value=question;
        form.elements.description.focus();
      }
    };
    reply.append(draft);
    $("chat-log").scrollTop=$("chat-log").scrollHeight;
  }catch(error){
    if(turn===chatTurn)$("chat-status").textContent=error.message;
  }finally{
    if(turn===chatTurn)$("chat-send").disabled=false;
  }
};
