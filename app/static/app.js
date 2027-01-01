const byId = id => document.getElementById(id);
const currencyFormatter = new Intl.NumberFormat("en-IN", {style:"currency", currency:"INR"});
const money = value => currencyFormatter.format(value);
const sessionDateTime = new Intl.DateTimeFormat("en-IN", {
  day:"2-digit", month:"short", year:"numeric",
  hour:"2-digit", minute:"2-digit", hour12:true
});
let fares = [];
let offset = 0;
let busy = false;
let paymentId = null;
let durationId = null;
let remarksId = null;
let searchResults = [];
let searchVersion = 0;
let searchTimer;
function searchQuery() { return byId("session-search").value.trim(); }
function duration(seconds) {
  const n = Math.max(0, Math.floor(seconds));
  return [Math.floor(n / 3600), Math.floor(n / 60) % 60, n % 60].map(v => String(v).padStart(2,"0")).join(":");
}
function activeFare() { return fares.find(f => f.ended_at === null); }
function secondsFor(fare) {
  if (fare.ended_at !== null) return fare.elapsed_seconds;
  return Math.max(0, (fare.ended_at ?? (Date.now()/1000 + offset)) - fare.started_at);
}
function tick() {
  const active = activeFare();
  const shown = active || fares[0];
  byId("timer").textContent = shown ? duration(secondsFor(shown)) : "00:00:00";
  byId("amount").textContent = money(shown ? (active ? secondsFor(active)*active.hourly_rate/3600 : Number(shown.fare)) : 0);
}
function render() {
  const active = activeFare();
  byId("status").textContent = active ? "Running" : fares.length ? "Completed" : "Idle";
  byId("status").classList.toggle("active", Boolean(active));
  byId("customer").textContent = active ? active.name + " · " + money(active.hourly_rate) + "/hr" : fares.length ? "Last session · " + fares[0].name : "No active session";
  byId("start").disabled = Boolean(active) || busy;
  byId("end").disabled = !active || busy;
  byId("reset-open").disabled = busy;
  for (const el of byId("fare-form").querySelectorAll("input")) el.disabled = Boolean(active) || busy;
  byId("choose-contact").disabled = Boolean(active) || busy;
  const tbody = byId("history");
  tbody.replaceChildren();
  const visibleFares = searchQuery() ? searchResults : fares;
  for (const fare of visibleFares) {
    const row = document.createElement("tr");
    for (const value of [sessionDateTime.format(new Date(fare.started_at * 1000)), fare.name, fare.phone, money(fare.hourly_rate)]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    const durationCell = document.createElement("td");
    if (fare.ended_at !== null && !fare.duration_locked) {
      const edit = document.createElement("button");
      edit.type = "button";
      edit.className = "payment-link";
      edit.textContent = duration(fare.elapsed_seconds) + " · Edit";
      edit.disabled = busy;
      edit.addEventListener("click", () => openDuration(fare));
      durationCell.appendChild(edit);
    } else durationCell.textContent = duration(fare.elapsed_seconds);
    row.appendChild(durationCell);
    for (const value of [money(Number(fare.fare)), fare.ended_at === null ? "Running" : "Completed"]) {
      const cell = document.createElement("td");
      cell.textContent = value;
      row.appendChild(cell);
    }
    const payment = document.createElement("td");
    if (fare.ended_at !== null && !fare.payment_locked) {
      const button = document.createElement("button");
      button.type = "button";
      button.className = "payment-link";
      button.textContent = fare.money_received === null ? "Record payment" : money(Number(fare.money_received)) + " · Edit";
      button.disabled = busy;
      button.addEventListener("click", () => openPayment(fare));
      payment.appendChild(button);
    } else payment.textContent = fare.money_received === null ? "—" : money(Number(fare.money_received)) + " · Saved";
    row.appendChild(payment);
    const balance = document.createElement("td");
    balance.textContent = fare.balance === null ? "—" : money(Number(fare.balance));
    row.appendChild(balance);
    const remarks = document.createElement("td");
    const editRemarks = document.createElement("button");
    editRemarks.type = "button";
    editRemarks.className = "payment-link remarks-link";
    editRemarks.textContent = fare.remarks ? fare.remarks + " · Edit" : "Add remarks";
    editRemarks.disabled = busy;
    editRemarks.addEventListener("click", () => openRemarks(fare));
    remarks.appendChild(editRemarks);
    row.appendChild(remarks);
    tbody.appendChild(row);
  }
  byId("empty").textContent = searchQuery() ? "No matching sessions." : "No sessions yet.";
  byId("empty").hidden = visibleFares.length > 0;
  tick();
}
// The Android app exposes the system contact picker when available.
if (window.TrackTorContacts && typeof window.TrackTorContacts.pickPhone === "function") {
  byId("choose-contact").hidden = false;
  byId("choose-contact").addEventListener("click", () => window.TrackTorContacts.pickPhone());
}
window.tracktorContactSelected = (name, phone) => {
  const digits = String(phone || "").replace(/\D/g, "");
  if (!digits) return;
  // TrackTor currently accepts ten-digit phone numbers.
  byId("phone").value = digits.length === 12 && digits.startsWith("91") ? digits.slice(2) : digits;
  if (!byId("name").value.trim() && name) byId("name").value = name;
};
async function request(url, options) {
  return window.tracktorLocalRequest(url, options);
}
async function refresh() {
  const [recent, summary] = await Promise.all([
    request("/api/fares"),
    request("/api/balance-summary")
  ]);
  fares = recent;
  byId("yet-to-receive").textContent = money(Number(summary.yet_to_receive));
  // Align the live clock with the stored session timestamp.
  const active = activeFare();
  if (active) offset = active.started_at + active.elapsed_seconds - Date.now()/1000;
  render();
  if (searchQuery()) await loadSearch();
}
async function loadSearch() {
  const query = searchQuery();
  const version = ++searchVersion;
  if (!query) return;
  try {
    const results = await request("/api/fares?q=" + encodeURIComponent(query));
    if (version !== searchVersion || query !== searchQuery()) return;
    searchResults = results;
    render();
  } catch (error) {
    if (version === searchVersion) showError(error);
  }
}
byId("session-search").addEventListener("input", () => {
  ++searchVersion;
  clearTimeout(searchTimer);
  searchResults = [];
  render();
  if (searchQuery()) searchTimer = setTimeout(loadSearch, 250);
});
function showError(error) {
  byId("error").textContent = error.message || "Unable to connect. Please try again.";
  byId("error").hidden = false;
}
async function mutate(action) {
  if (busy) return;
  busy = true;
  byId("error").hidden = true;
  render();
  try { const result = await action(); await refresh(); return result; }
  catch (error) { showError(error); }
  finally { busy = false; render(); }
}
function openPayment(fare) {
  paymentId = fare.id;
  byId("payment-summary").textContent = fare.name + " · Fare " + money(Number(fare.fare));
  byId("received").value = fare.money_received ?? fare.fare;
  byId("payment-error").hidden = true;
  byId("payment-dialog").showModal();
}
function openDuration(fare) {
  durationId = fare.id;
  const seconds = Math.max(0, Math.floor(fare.elapsed_seconds));
  byId("duration-summary").textContent = fare.name + " · " + fare.phone;
  byId("edit-hours").value = Math.floor(seconds / 3600);
  byId("edit-minutes").value = Math.floor(seconds / 60) % 60;
  byId("edit-seconds").value = seconds % 60;
  byId("duration-error").hidden = true;
  byId("duration-dialog").showModal();
}
function openRemarks(fare) {
  remarksId = fare.id;
  byId("remarks-summary").textContent = fare.name + " · " + fare.phone;
  byId("remarks-text").value = fare.remarks || "";
  byId("remarks-error").hidden = true;
  byId("remarks-dialog").showModal();
}
byId("remarks-cancel").addEventListener("click", () => byId("remarks-dialog").close());
byId("remarks-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (busy || remarksId === null) return;
  busy = true;
  byId("remarks-save").disabled = true;
  byId("remarks-error").hidden = true;
  try {
    await request("/api/fares/" + remarksId + "/remarks", {
      method:"PUT", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({remarks:byId("remarks-text").value})
    });
    byId("remarks-dialog").close();
    await refresh();
  } catch (error) {
    if (byId("remarks-dialog").open) {
      byId("remarks-error").textContent = error.message;
      byId("remarks-error").hidden = false;
    } else showError(error);
  } finally {
    busy = false;
    byId("remarks-save").disabled = false;
    render();
  }
});
byId("duration-cancel").addEventListener("click", () => byId("duration-dialog").close());
byId("duration-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (busy || durationId === null) return;
  if (!window.confirm("Save this duration permanently? It cannot be edited again.")) return;
  const seconds = Number(byId("edit-hours").value) * 3600
    + Number(byId("edit-minutes").value) * 60 + Number(byId("edit-seconds").value);
  busy = true;
  byId("duration-save").disabled = true;
  byId("duration-error").hidden = true;
  try {
    await request("/api/fares/" + durationId + "/duration", {
      method:"PUT", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({elapsed_seconds:seconds})
    });
    byId("duration-dialog").close();
    await refresh();
  } catch (error) {
    if (byId("duration-dialog").open) {
      byId("duration-error").textContent = error.message;
      byId("duration-error").hidden = false;
    } else showError(error);
  } finally {
    busy = false;
    byId("duration-save").disabled = false;
    render();
  }
});
byId("payment-later").addEventListener("click", () => byId("payment-dialog").close());
byId("payment-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (busy || paymentId === null) return;
  if (!window.confirm("Save this payment permanently? It cannot be edited again.")) return;
  busy = true;
  byId("payment-save").disabled = true;
  byId("payment-error").hidden = true;
  try {
    await request("/api/fares/" + paymentId + "/payment", {
      method:"PUT", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({money_received:byId("received").value})
    });
    byId("payment-dialog").close();
    await refresh();
  } catch (error) {
    if (byId("payment-dialog").open) {
      byId("payment-error").textContent = error.message;
      byId("payment-error").hidden = false;
    } else showError(error);
  } finally {
    busy = false;
    byId("payment-save").disabled = false;
    render();
  }
});
byId("fare-form").addEventListener("submit", event => {
  event.preventDefault();
  const data = {name:byId("name").value, phone:byId("phone").value, hourly_rate:byId("rate").value};
  mutate(async () => {
    await request("/api/fares", {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(data)});
  });
});
byId("end").addEventListener("click", async () => {
  const active = activeFare();
  if (active) {
    const ended = await mutate(() => request("/api/fares/" + active.id + "/end", {method:"POST"}));
    if (ended) openPayment(ended);
  }
});
byId("reset-open").addEventListener("click", () => {
  byId("reset-error").hidden = true;
  byId("reset-dialog").showModal();
});
byId("reset-cancel").addEventListener("click", () => byId("reset-dialog").close());
byId("reset-form").addEventListener("submit", async event => {
  event.preventDefault();
  if (busy) return;
  busy = true;
  byId("reset-confirm").disabled = true;
  byId("reset-cancel").disabled = true;
  byId("reset-error").hidden = true;
  render();
  try {
    await request("/api/fares", {method:"DELETE"});
    ++searchVersion;
    clearTimeout(searchTimer);
    searchResults = [];
    fares = [];
    byId("session-search").value = "";
    byId("fare-form").reset();
    byId("yet-to-receive").textContent = money(0);
    byId("reset-dialog").close();
    await refresh();
  } catch (error) {
    if (byId("reset-dialog").open) {
      byId("reset-error").textContent = error.message;
      byId("reset-error").hidden = false;
    } else showError(error);
  } finally {
    busy = false;
    byId("reset-confirm").disabled = false;
    byId("reset-cancel").disabled = false;
    render();
  }
});
refresh().catch(showError);
setInterval(tick, 250);
