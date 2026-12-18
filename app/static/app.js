const $ = (id) => document.getElementById(id);
const form = $("ticket-form");
const filters = $("filters");
const dialog = $("editor");
const pageSize = 20;
let page = 0, total = 0, editing = null;

const transitions = {
  "Open": ["Assigned"],
  "Assigned": ["Open", "In Progress"],
  "In Progress": ["Assigned", "Resolved"],
  "Resolved": ["In Progress", "Closed"],
  "Closed": ["Open"],
};

async function request(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", ...options.headers },
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    const detail = Array.isArray(data.detail)
      ? data.detail.map(x => x.loc.slice(1).join(".") + ": " + x.msg).join("; ")
      : data.detail;
    throw new Error(detail || `Request failed (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
}

function notify(message, error = false) {
  $("notice").textContent = message;
  $("notice").className = error ? "error" : "";
}

function badge(value) {
  const span = document.createElement("span");
  span.className = "badge " + value.toLowerCase().replaceAll(" ", "-");
  span.textContent = value;
  return span;
}

function addCell(row, value) {
  const cell = row.insertCell();
  if (value instanceof Node) cell.appendChild(value);
  else cell.textContent = value;
  return cell;
}

function renderTickets(items) {
  const body = $("ticket-rows");
  body.replaceChildren();
  $("empty").hidden = items.length > 0;
  for (const ticket of items) {
    const row = body.insertRow();
    addCell(row, "#" + ticket.id);
    addCell(row, ticket.title);
    addCell(row, ticket.employee);
    addCell(row, badge(ticket.priority));
    addCell(row, badge(ticket.status));
    addCell(row, ticket.assignee || "Unassigned");
    const edit = document.createElement("button");
    edit.textContent = "Manage";
    edit.onclick = () => openEditor(ticket);
    addCell(row, edit);
  }
}

async function load() {
  try {
    const query = new URLSearchParams({ limit: pageSize, offset: page * pageSize });
    for (const [key, value] of new FormData(filters)) {
      if (value.trim()) query.set(key, value.trim());
    }
    const [data, summary] = await Promise.all([
      request("/api/tickets?" + query), request("/api/summary")
    ]);
    total = data.total;
    if (page > 0 && page * pageSize >= total) {
      page--;
      return load();
    }
    renderTickets(data.items);
    for (const key of ["total", "open", "active", "resolved", "critical"]) {
      $(key).textContent = summary[key];
    }
    $("count").textContent = `${total} matching ticket${total === 1 ? "" : "s"}`;
    $("page").textContent = `Page ${page + 1} of ${Math.max(1, Math.ceil(total / pageSize))}`;
    $("previous").disabled = page === 0;
    $("next").disabled = (page + 1) * pageSize >= total;
  } catch (error) {
    notify(error.message, true);
  }
}

function openEditor(ticket = null) {
  editing = ticket;
  form.reset();
  $("form-message").textContent = "";
  $("editor-title").textContent = ticket ? `Manage ticket #${ticket.id}` : "Create ticket";
  $("edit-only").hidden = !ticket;
  $("delete-ticket").hidden = !ticket;
  if (ticket) {
    for (const field of ["employee", "title", "description", "priority", "assignee"]) {
      form.elements[field].value = ticket[field] ?? "";
    }
    const status = form.elements.status;
    status.replaceChildren();
    for (const value of [ticket.status, ...transitions[ticket.status]]) {
      status.add(new Option(value, value));
    }
  }
  dialog.showModal();
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = Object.fromEntries(new FormData(form));
  $("save").disabled = true;
  $("delete-ticket").disabled = true;
  try {
    if (editing) {
      payload.assignee = payload.assignee.trim() || null;
      await request("/api/tickets/" + editing.id, { method: "PATCH", body: JSON.stringify(payload) });
      notify("Ticket updated.");
    } else {
      delete payload.status;
      delete payload.assignee;
      await request("/api/tickets", { method: "POST", body: JSON.stringify(payload) });
      notify("Ticket created.");
      page = 0;
    }
    dialog.close();
    await load();
  } catch (error) {
    $("form-message").textContent = error.message;
  } finally {
    $("save").disabled = false;
    $("delete-ticket").disabled = false;
  }
});

$("delete-ticket").onclick = async () => {
  if (!editing || !confirm(`Permanently delete ticket #${editing.id}?`)) return;
  $("save").disabled = true;
  $("delete-ticket").disabled = true;
  try {
    await request("/api/tickets/" + editing.id, { method: "DELETE" });
    dialog.close();
    notify("Ticket deleted.");
    await load();
  } catch (error) {
    $("form-message").textContent = error.message;
  } finally {
    $("save").disabled = false;
    $("delete-ticket").disabled = false;
  }
};
$("new-ticket").onclick = () => openEditor();
$("close-dialog").onclick = () => dialog.close();
filters.onsubmit = event => { event.preventDefault(); page = 0; notify(""); load(); };
$("reset-filters").onclick = () => { filters.reset(); page = 0; notify(""); load(); };
$("previous").onclick = () => { if (page > 0) { page--; load(); } };
$("next").onclick = () => { if ((page + 1) * pageSize < total) { page++; load(); } };
load();
