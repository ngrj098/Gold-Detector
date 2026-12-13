const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const source = fs.readFileSync(path.join(__dirname, "../gold_detector/web/app.js"), "utf8")
  .replace(/\bboot\(\);\s*$/, "");
const ok = value => ({ ok: true, status: 200, json: async () => value });

function fixture(fetch) {
  const timers = new Map();
  let id = 0;
  const ctx = vm.createContext({
    AbortController, DOMException, fetch,
    window: { addEventListener() {} },
    document: { hidden: false, querySelector: () => ({ addEventListener() {} }), addEventListener() {} },
    localStorage: { getItem: () => null },
    performance: { now: () => 0 },
    setTimeout(fn, ms) { const key = ++id; timers.set(key, { fn, ms }); return key; },
    clearTimeout(key) { timers.delete(key); },
    notices: [], results: [],
  });
  const run = code => vm.runInContext(code, ctx);
  run(source);
  run(`
    setConn = message => notices.push(message);
    refreshScan = async (seq, signal) => {
      const data = await getJSON("api/scan", signal);
      if (!signal.aborted && seq === state.seq) results.push(data);
    };
  `);
  function fire(ms) {
    const found = [...timers].find(([, timer]) => timer.ms === ms);
    assert.ok(found, 'Expected timer at ' + ms + ' ms');
    timers.delete(found[0]);
    return found[1].fn();
  }
  return { ctx, run, fire, timers };
}

test("a hung fetch times out, then auto polling succeeds", async () => {
  let calls = 0;
  let firstSignal;
  const f = fixture((_, { signal }) => {
    if (calls++ === 0) { firstSignal = signal; return new Promise(() => {}); }
    return Promise.resolve(ok("recovered"));
  });
  const first = f.run("tick()");
  f.fire(8000);
  await first;
  assert.equal(firstSignal.aborted, true);
  assert.match(f.ctx.notices[0], /Request timed out.*Retrying/);
  await f.fire(1000);
  assert.deepEqual(f.ctx.results, ["recovered"]);
  assert.equal(f.ctx.notices.at(-1), null);
  assert.equal(f.timers.size, 1);
});

test("the deadline also bounds a hanging JSON body", async () => {
  const f = fixture(async () => ({ok:true, status:200, json:() => new Promise(() => {})}));
  const result = f.run('getJSON("api/scan")');
  await Promise.resolve();
  f.fire(8000);
  await assert.rejects(result, /Request timed out/);
  assert.equal(f.timers.size, 0);
});

test("a newer refresh cancels an older request and owns UI and retry timer", async () => {
  const pending = [];
  const f = fixture((_, { signal }) => new Promise(resolve => pending.push({ signal, resolve })));
  const first = f.run("tick()");
  const second = f.run("tick()");
  assert.equal(pending[0].signal.aborted, true);
  pending[1].resolve(ok("new"));
  await second;
  pending[0].resolve(ok("old"));
  await first;
  assert.deepEqual(f.ctx.results, ["new"]);
  assert.deepEqual(f.ctx.notices, [null]);
  assert.equal(f.timers.size, 1);
});

test("ordinary HTTP errors still retry and recover", async () => {
  let attempts = 0;
  const f = fixture(async () => attempts++ === 0 ? {ok:false,status:503} : ok("healthy"));
  await f.run("tick()");
  assert.match(f.ctx.notices[0], /HTTP 503.*Retrying/);
  await f.fire(1000);
  assert.deepEqual(f.ctx.results, ["healthy"]);
  assert.equal(f.ctx.notices.at(-1), null);
});
