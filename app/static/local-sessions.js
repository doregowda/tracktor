// Device-local session store. No session data is sent to the web server.
(function (root) {
  "use strict";
  const KEY = "tracktor.sessions.v1";
  function createStore(storageProvider, now = () => Date.now() / 1000) {
    function read() {
      try {
        const raw = storageProvider().getItem(KEY);
        if (raw === null) return {nextId:1, rows:[]};
        const data = JSON.parse(raw);
        if (!data || !Number.isSafeInteger(data.nextId) || !Array.isArray(data.rows)) throw new Error();
        return data;
      } catch (_) {
        throw new Error("Device storage could not be read. Check that WebView DOM storage is enabled.");
      }
    }
    function write(data) {
      try { storageProvider().setItem(KEY, JSON.stringify(data)); }
      catch (_) { throw new Error("Device storage could not be saved. Check available storage and WebView settings."); }
    }
    const seconds = (row, end) => row.ended_at !== null && row.duration !== null
      ? row.duration : Math.max(0, end - row.started_at);
    const fareCents = (row, end) => Math.round(seconds(row, end) * row.rate / 3600);
    const amount = cents => (cents / 100).toFixed(2);
    function present(row) {
      const end = row.ended_at === null ? now() : row.ended_at;
      return {
        id:row.id, name:row.name, phone:row.phone, hourly_rate:row.rate / 100,
        started_at:row.started_at, ended_at:row.ended_at, elapsed_seconds:seconds(row, end),
        fare:amount(fareCents(row, end)),
        money_received:row.received === null ? null : amount(row.received),
        balance:row.balance === null ? null : amount(row.balance),
        payment_locked:row.payment_locked, duration_locked:row.duration_locked, remarks:row.remarks
      };
    }
    function centsFrom(value, max, label) {
      const n = Number(value);
      if (value === "" || value == null || !Number.isFinite(n) || n < 0 || n > max ||
          Math.abs(n * 100 - Math.round(n * 100)) > 0.00001) throw new Error("Invalid " + label + ".");
      return Math.round(n * 100);
    }
    return async function request(path, options = {}) {
      const url = new URL(path, "https://local.invalid");
      const method = options.method || "GET";
      const data = options.body ? JSON.parse(options.body) : {};
      const state = read();
      const rows = state.rows;
      if (url.pathname === "/api/fares" && method === "GET") {
        const query = (url.searchParams.get("q") || "").trim().toLowerCase();
        return rows.slice().reverse().filter(row => !query ||
          [row.name, row.phone, row.remarks].some(v => v.toLowerCase().includes(query)))
          .slice(0, 50).map(present);
      }
      if (url.pathname === "/api/balance-summary" && method === "GET") {
        const latest = new Map();
        rows.filter(row => row.ended_at !== null)
          .sort((a,b) => b.ended_at - a.ended_at || b.id - a.id)
          .forEach(row => { if (!latest.has(row.phone)) latest.set(row.phone, row.balance || 0); });
        return {yet_to_receive:amount([...latest.values()].reduce((a,b) => a + b, 0))};
      }
      if (url.pathname === "/api/fares" && method === "DELETE") {
        const count = rows.length;
        state.rows = [];
        write(state);
        return {deleted_sessions:count, yet_to_receive:"0.00"};
      }
      if (url.pathname === "/api/fares" && method === "POST") {
        const name = String(data.name || "").trim();
        const phone = String(data.phone || "");
        const rate = centsFrom(data.hourly_rate, 1000000, "hourly rate");
        if (!name || name.length > 100) throw new Error("Enter a customer name.");
        if (!/^\d{10}$/.test(phone)) throw new Error("Phone number must contain exactly 10 digits.");
        if (!rate) throw new Error("Hourly rate must be greater than zero.");
        if (rows.some(row => row.ended_at === null)) throw new Error("End the running session first.");
        const row = {id:state.nextId++, name, phone, rate, started_at:now(), ended_at:null,
          received:null, opening:0, balance:null, duration:null, payment_locked:false,
          duration_locked:false, remarks:""};
        rows.push(row);
        write(state);
        return present(row);
      }
      const match = url.pathname.match(/^\/api\/fares\/(\d+)\/(end|payment|duration|remarks)$/);
      if (!match) throw new Error("Unknown session operation.");
      const row = rows.find(item => item.id === Number(match[1]));
      if (!row) throw new Error("Session not found.");
      const action = match[2];
      if (action === "end" && method === "POST") {
        if (row.ended_at === null) {
          const previous = rows.filter(r => r.id !== row.id && r.phone === row.phone && r.ended_at !== null)
            .sort((a,b) => b.ended_at - a.ended_at || b.id - a.id)[0];
          row.opening = previous ? previous.balance || 0 : 0;
          row.ended_at = now();
          row.balance = row.opening + fareCents(row, row.ended_at) - (row.received || 0);
        }
      } else if (action === "payment" && method === "PUT") {
        if (row.ended_at === null || row.payment_locked) throw new Error("Payment cannot be edited.");
        row.received = centsFrom(data.money_received, 1000000000, "payment");
        row.payment_locked = true;
        row.balance = row.opening + fareCents(row, row.ended_at) - row.received;
      } else if (action === "duration" && method === "PUT") {
        if (row.ended_at === null || row.duration_locked) throw new Error("Duration cannot be edited.");
        if (!Number.isInteger(data.elapsed_seconds) || data.elapsed_seconds < 0 || data.elapsed_seconds > 315360000)
          throw new Error("Invalid duration.");
        row.duration = data.elapsed_seconds;
        row.duration_locked = true;
        row.balance = row.opening + fareCents(row, row.ended_at) - (row.received || 0);
      } else if (action === "remarks" && method === "PUT") {
        if (typeof data.remarks !== "string" || data.remarks.length > 1000) throw new Error("Invalid remarks.");
        row.remarks = data.remarks.trim();
      } else throw new Error("Unknown session operation.");
      write(state);
      return present(row);
    };
  }
  if (typeof module !== "undefined" && module.exports) module.exports = {createStore};
  else root.tracktorLocalRequest = createStore(() => root.localStorage);
})(typeof globalThis !== "undefined" ? globalThis : this);
