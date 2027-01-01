const test = require("node:test");
const assert = require("node:assert/strict");
const {createStore} = require("../app/static/local-sessions.js");

function fixture() {
  const values = new Map();
  const storage = {
    getItem:key => values.has(key) ? values.get(key) : null,
    setItem:(key, value) => values.set(key, value)
  };
  let time = 1000;
  return {storage, advance:n => { time += n; }, store:() => createStore(() => storage, () => time)};
}
const post = data => ({method:"POST", body:JSON.stringify(data)});
const put = data => ({method:"PUT", body:JSON.stringify(data)});

test("sessions persist across store instances and balances carry forward", async () => {
  const f = fixture();
  let request = f.store();
  const input = {name:"Ada", phone:"9876543210", hourly_rate:"60"};
  const first = await request("/api/fares", post(input));
  f.advance(3600);
  const ended = await request("/api/fares/" + first.id + "/end", {method:"POST"});
  assert.equal(ended.fare, "60.00");
  await request("/api/fares/" + first.id + "/payment", put({money_received:"40"}));
  request = f.store();
  assert.equal((await request("/api/fares"))[0].balance, "20.00");
  const second = await request("/api/fares", post(input));
  f.advance(1800);
  const result = await request("/api/fares/" + second.id + "/end", {method:"POST"});
  assert.equal(result.balance, "50.00");
  assert.equal((await request("/api/balance-summary")).yet_to_receive, "50.00");
  await request("/api/fares/" + second.id + "/remarks", put({remarks:"Airport"}));
  assert.equal((await request("/api/fares?q=airport"))[0].id, second.id);
  const edited = await request("/api/fares/" + second.id + "/duration", put({elapsed_seconds:900}));
  assert.equal(edited.balance, "35.00");
  await assert.rejects(request("/api/fares/" + second.id + "/duration", put({elapsed_seconds:1})));
  await assert.rejects(request("/api/fares/" + first.id + "/payment", put({money_received:"1"})));
  assert.equal((await request("/api/fares", {method:"DELETE"})).deleted_sessions, 2);
  assert.deepEqual(await f.store()("/api/fares"), []);
  assert.equal((await f.store()("/api/balance-summary")).yet_to_receive, "0.00");
});

test("unavailable storage reports an error instead of using the server", async () => {
  const request = createStore(() => { throw new Error("Unavailable"); });
  await assert.rejects(request("/api/fares"), /Device storage/);
});
