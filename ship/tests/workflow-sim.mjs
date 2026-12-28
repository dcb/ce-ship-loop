import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { AsyncLocalStorage } from "node:async_hooks";
import { existsSync, mkdirSync, readdirSync, readFileSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";

const [scenario, root] = process.argv.slice(2);
const disputed = scenario.startsWith("decision-");
const coreCase = scenario.startsWith("core-"), coreDisagrees = scenario === "core-disagree";
const coreGo = ["core-go", "core-long", "core-reader-limit", "core-builder-limit"].includes(scenario);
const nearBudget = scenario === "decision-budget";
const pictureRepair = ["pictures-repair", "picture-other", "picture-words"].includes(scenario);
const pictureWide = scenario === "picture-wide";
const pictureWithdraw = scenario === "picture-withdraw" || pictureWide;
const pictureResume = scenario === "picture-resume", pictureLate = scenario === "picture-late";
const pictureCase = pictureRepair || pictureWithdraw || pictureResume || pictureLate || ["pictures", "pictures-chat"].includes(scenario);
const wide = scenario === "wide", wideRebase = scenario === "wide-rebase", wideTimeout = scenario === "wide-timeout";
const manualWide = scenario === "manual-wide";
const supplemental = ["review-retry", "review-ignored"].includes(scenario);
const ownerWords = "It's approved exactly as shown.\nKeep the shorter text.";
const repo = join(root, "repo"), bin = join(root, "bin"), sent = join(root, "sent");
mkdirSync(repo, { recursive: true }); mkdirSync(bin);
const shipBin = join(bin, "ship"), source = fileURLToPath(new URL("../ship.py", import.meta.url));
writeFileSync(shipBin, `#!/bin/sh
if test "$SIM_CASE" = old-run; then
    case " $* " in
      *" status "*) printf '%s\n' '{"ok":true,"code":0,"message":"Existing run","version":"v2.14"}'; exit;;
    esac
fi
if test "$SIM_CASE" = picture-resume; then
    case " $* " in
      *" --writer run-0 commit U1 "*) printf '%s\n' '{"ok":false,"code":2,"message":"Fixture hold after approval"}'; exit 2;;
    esac
fi
if test "$SIM_CASE" = wide-timeout; then exec python3 "$SIM_TIMES/timeout-ship.py" "$@"; fi
exec python3 '${source}' "$@"
`, { mode: 0o700 });
if (wideTimeout) writeFileSync(join(root, "timeout-ship.py"), `
import sys
sys.path.insert(0, ${JSON.stringify(join(source, ".."))})
import ship, record
real = record.run_command
def command(cmd, cwd, log, variables, lock, limit):
    if "sleep 20" in cmd:
        assert limit == 60 and int(variables["SHIP_DEADLINE"]) > 0
        limit = 0.1
    return real(cmd, cwd, log, variables, lock, limit)
record.run_command = command
raise SystemExit(ship.main(sys.argv[1:]))
`);
writeFileSync(join(bin, "t3"), `#!/bin/sh
if test "$1 $2" = "workflow show"; then cat "$SIM_TIMES/$3.json"; exit; fi
if test "$1 $2" = "thread show"; then cat "$SIM_TIMES/thread-$3.json" 2>/dev/null; exit; fi
if test "$1 $2" = "workflow signal"; then printf '%s\n' "$*" >> "$SIM_TIMES/signals"; exit; fi
if test -e "$SIM_NOTICE.fail"; then rm "$SIM_NOTICE.fail"; exit 1; fi
printf "%s\\n" "$4" >> "$SIM_NOTICE"
`, { mode: 0o700 });
Object.assign(process.env, { SHIP_STATE: join(root, "state"), SHIP_WORKFLOW_SHIP: shipBin, SIM_NOTICE: sent, SIM_TIMES: root, SIM_CASE: scenario,
  PATH: bin + ":" + process.env.PATH, GIT_AUTHOR_NAME: "Trial", GIT_COMMITTER_NAME: "Trial",
  GIT_AUTHOR_EMAIL: "trial@example.test", GIT_COMMITTER_EMAIL: "trial@example.test" });
const cli = (command, args, cwd = repo) => execFileSync(command, args, { cwd, encoding: "utf8", stdio: ["ignore", "pipe", "ignore"] });
const ship = (...args) => {
  try { return JSON.parse(cli(shipBin, ["--json", ...args])); }
  catch (error) { return JSON.parse(error.stdout); }
};
let plan = `# Plan\n\n### U1. First\n**Size:** 180 lines\n${scenario.startsWith("area") ? "**Area:** basics\n" : ""}${pictureCase ? "**Pictures:** yes\n" : ""}${scenario === "worst" || nearBudget ? "**Review:** security, database, usability\n" : ""}\nBuild it.\n`;
if (supplemental) plan += "\n**Review:** security\n";
if (coreCase) plan += "\n**Core first:** Store one order with one lock.\n";
if (pictureCase && !pictureResume || ["quota", "area-no-repair"].includes(scenario)) plan += "\n### U2. Second\n**Builder:** sol\n\nBuild separately.\n";
const setup = `test -e "${root}/opened" || { touch "${root}/opened"; exit 1; }`;
const wideCommand = `git rev-parse 'HEAD^{tree}' >> '${root}/wide-trees'; touch '${root}/wide-started'; until test -e '${root}/reader-started'; do sleep .02; done; test "$(git rev-parse HEAD^)" = "$SHIP_BASE" || exit 2; if grep -qx build-1 U1.txt; then echo 'The wide layout fails'; exit 1; fi`;
writeFileSync(join(repo, "ship.toml"), 'branch="main"\ncheck="true"\ncheck_step="true"\n' +
  `check_area="${scenario.startsWith("area") ? "false" : "true"}"\n` +
  (wide ? `check_beside=${JSON.stringify(wideCommand)}\n` : "") +
  (pictureWide ? 'check_beside="if test -f U1.txt && grep -qx build-1 U1.txt; then echo Screen fails at a wide width; exit 1; fi"\n' : "") +
  (wideRebase ? 'check_beside="git rev-parse HEAD"\n' : "") +
  (manualWide ? 'check_beside="true"\n' : "") +
  (wideTimeout ? 'check_minutes=9\nbeside_minutes=1\ncheck_beside="if grep -qx build-1 U1.txt; then sleep 20; fi"\n' : "") +
  (scenario === "setup" ? `setup=${JSON.stringify(setup)}\n` : scenario === "worst" || nearBudget ?
    '[specialists]\nsecurity=["**"]\ndatabase=["**"]\nusability=["**"]\n' : ""));
writeFileSync(join(repo, "plan.md"), plan);
const overlapFile = "first\nsecond\nthird\nfourth\nfifth\n";
if (wideRebase) writeFileSync(join(repo, "U1.txt"), overlapFile);
cli("git", ["init", "-qb", "main"]); cli("git", ["add", "."]); cli("git", ["commit", "-qm", "start"]);
const run = ship("start", "plan.md").run, statusOf = () => ship("--run", run, "status"), notices = () => existsSync(sent) ? readFileSync(sent, "utf8") : "";
const events = () => readFileSync(join(root, "state", "runs", run, "record.jsonl"), "utf8").trim().split("\n").map(line => JSON.parse(line));
if (manualWide) {
  const opened = ship("next", "U1");
  writeFileSync(join(opened.checkout, "work.txt"), "A manual change\n");
  const [lead] = ship("review", "U1").reviewers;
  const reviewed = join(root, "review.json"), message = join(root, "commit.txt");
  writeFileSync(reviewed, JSON.stringify({ read: ["work.txt"], findings: [], earlier: [] }));
  writeFileSync(message, "Finish the unit\n");
  assert.equal(ship("submit", "--key", lead.key, reviewed).code, 0);
  const refused = ship("commit", "U1", "--message-file", message);
  assert.match(refused.next, /--json review U1 --check/);
  assert.match(refused.message, /--beside --tree TREE/);
  const candidate = ship("review", "U1", "--check");
  assert.equal(ship("review", "U1", "--beside", "--tree", candidate.tree).code, 0);
  assert.equal(ship("commit", "U1", "--message-file", message).code, 0);
  process.exit(0);
}
const context = new AsyncLocalStorage(), flows = new Map(), data = new Map(), history = [], pending = new Set(), mail = new Map(), openQuestions = new Map();
const effect = run => ({ run, *[Symbol.iterator]() { return yield this; } });
const phaseSpans = { "build-1": [0, 60], "build-2": [150, 210], "read-1-1-lead": [60, 120],
  "read-2-1-lead": [210, 230], "read-2-2-lead": [230, 250], "read-2-3-lead": [250, 270],
  "beside-1": [60, 150], "beside-2": [210, 240] };
const timed = (kind, name, body) => effect(async () => {
  const row = context.getStore(), startedAt = new Date();
  try { return await body(); }
  finally {
    const span = wide ? phaseSpans[name] : pictureRepair && kind === "ask" ? name === "look-1" ? [60, 120] : [150, 210]
      : /^core-\d+(?:-try-\d+)?$/.test(name) ? name.includes("-try-") ? [160, 220] :
        [+name.split("-")[1] * 100, +name.split("-")[1] * 100 + 60] : null;
    row.steps.push({ kind, name, startedAt: span ? new Date((600 + span[0]) * 1000) : startedAt,
      endedAt: span ? new Date((600 + span[1]) * 1000) : new Date() });
  }
});
async function drive(iterator) {
  let next = iterator.next();
  while (!next.done) {
    let value;
    try { value = await next.value.run(); } catch (error) { next = iterator.throw(error); continue; }
    next = iterator.next(value);
  }
  return next.value;
}
const step = (name, _, body) => timed("step", name, async () => {
  const local = context.getStore();
  assert(!local.names.has(name), name); local.names.add(name);
  if (!local.journal.has(name)) local.journal.set(name, await body.run());
  return local.journal.get(name);
});
step.try = (name, options, body) => step(name, options, effect(async () => {
  try { return { outcome: "done", value: await body.run() }; }
  catch (error) { return { outcome: "failed", reason: error.message }; }
}));
class Stop extends Error {}
const blocked = new Set(scenario === "pause" ? ["dispatch", "unit"] : []);
let dispatchError = "Fixture missing unit version\nsecond line";
function execute(row) {
  const { id, input } = row;
  row.names = new Set();
  row.status = "running";
  const task = new Promise((resolve, reject) => setImmediate(() => context.run(row, async () => {
    const { body, onEnd } = flows.get(row.workflow);
    try {
      try { await body(input, { id }).run(); row.status = "completed"; }
      catch (error) {
        row.detail = error.message;
        if (error instanceof Stop) row.status = "stopped";
        else if (scenario === "pause" && error.message.startsWith("Fixture")) {
          row.status = "paused";
          return resolve();
        } else throw error;
      }
      if (onEnd) {
        writeFileSync(join(root, id + ".json"), JSON.stringify({ steps: row.steps }));
        await onEnd(input, { id, outcome: row.status, reason: row.detail }).run();
      }
      resolve();
    } catch (error) { reject(error); }
  })));
  pending.add(task); task.then(() => pending.delete(task), () => {});
}
const start = (flow, input, { key }) => effect(() => {
  const earlier = history.find(r => r.key === key && r.workflow === flow.name);
  if (earlier) return { runId: earlier.id };
  if (flow.name === "ship-unit" && blocked.has("dispatch")) throw new Error(dispatchError);
  const id = "run-" + history.length, row = { id, key, input, workflow: flow.name, journal: new Map(), agents: 0, steps: [] };
  history.push(row);
  execute(row);
  return { runId: id };
});
const sleep = [];
let additionalDraft, partialDraft;
const pictureReport = "R77-lead-3. Internal finding and test details. ".repeat(120).trim();
const show = [
  { file: "overview.png", caption: "The main view lists the files." },
  { file: "details.png", caption: "Selecting a file opens its details." },
  { file: "empty.png", caption: "An empty list explains how to add a file." },
  { file: "mobile.png", caption: "On a phone, the details open below the list." },
  { file: "keyboard.png", caption: "A border shows which file has keyboard focus." },
];
const changes = ["The list shows file types.", "The drawing put the details above the list.", "On a phone they appear below it."];
let pictureQuestions = 0;
const until = async predicate => {
  for (let n = 0; n < 300 && !predicate(); n++) await new Promise(resolve => setTimeout(resolve, 20));
  assert(predicate(), "the other workflow branch never started");
};
const fakePng = (path, shade) => cli("python3", ["-c", `
import struct, sys, zlib
from pathlib import Path
def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
pixel = bytes([0, int(sys.argv[2]), int(sys.argv[2]), int(sys.argv[2])])
Path(sys.argv[1]).write_bytes(b"\\x89PNG\\r\\n\\x1a\\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    + chunk(b"IDAT", zlib.compress(pixel)) + chunk(b"IEND", b""))
`, path, String(shade)]);
let now = Date.now();
Date.now = () => now;
const yes = value => ({ value });
globalThis.Effect = { gen: f => effect(() => drive(f())), fn: f => (...args) => effect(() => drive(f(...args))),
  suspend: f => effect(() => f().run()), ignoreCause: input => effect(async () => { try { await input.run(); } catch {} }),
  onError: (input, handler) => effect(async () => {
    try { return await input.run(); }
    catch (error) { await handler({ reasons: [{ _tag: "Fail", error }] }).run(); throw error; }
  }),
  sync: effect, promise: effect, map: (input, f) => effect(async () => f(await input.run())), as: (input, value) => effect(async () => { await input.run(); return value; }),
  fail: error => effect(() => { throw error; }), all: xs => effect(() => Promise.all(xs.map(x => x.run()))) };
globalThis.Option = { isNone: x => !x, getOrUndefined: x => x?.value, getOrNull: x => x?.value ?? null };
const schema = { check: () => schema };
globalThis.Schema = new Proxy({}, { get: (_, name) => name === "String" ? schema : () => schema });
globalThis.T3 = { workflow: (name, options, body) => flows.set(name, { ...options, body }), step, start,
  stop: reason => effect(() => { throw new Stop(reason); }), title: () => effect(() => {}),
  within: (pool, _options, body) => effect(() => {
    const chain = data.get(pool) ?? Promise.resolve(), task = chain.then(() => body.run());
    data.set(pool, task.catch(() => {})); return task;
  }),
  runs: ({ workflow, keyPrefix, limit }) => effect(() => history.filter(x => x.workflow === workflow && x.key.startsWith(keyPrefix)).reverse().slice(0, limit)),
  store: { entry: key => ({ get: effect(() => {
    if (key.startsWith("ship/quota/") && context.getStore().workflow === "ship-unit" && blocked.has("unit"))
      throw new Error("Fixture unit journal failure");
    return data.has(key) ? yes(data.get(key)) : undefined;
  }),
    set: value => effect(() => data.set(key, value)), update: f => effect(() => {
      const next = f(data.has(key) ? yes(data.get(key)) : undefined);
      if (next === undefined) { data.delete(key); return undefined; }
      data.set(key, next);
      return yes(next);
    }) }) },
  signal: ({ runId, wait }, value) => effect(() => {
    const key = runId + "/" + wait, listener = mail.get(key);
    if (typeof listener === "function") listener(yes(value)); else mail.set(key, yes(value));
  }),
  wait: name => effect(() => new Promise(resolve => {
    const key = context.getStore().id + "/" + name;
    if (mail.has(key)) resolve(mail.get(key)); else mail.set(key, resolve);
  })),
  sleep: (name, ms) => effect(() => name.startsWith("withdraw-handoff-") ? new Promise(resolve => setImmediate(resolve)) :
    (assert(ms > 0), sleep.push(ms), now += ms)),
  withdraw: ({ run, name }) => effect(() => {
    const key = run + "/" + name, finish = openQuestions.get(key);
    if (!finish) return "not_open";
    openQuestions.delete(key);
    finish(undefined);
    return "withdrawn";
  }),
  ask: (name, spec) => timed("ask", name, async () => {
    if (name.startsWith("quota-reset-")) {
      assert.equal(data.get("ship/quota/codex"), -1);
      return yes({ choice: "Account reset", answeredBy: "T3 Connect", answeredAt: "test-reset" });
    }
    if (pictureCase) {
      pictureQuestions++;
      const [heading] = spec.title.split("\n"), dir = heading.replace("Review these pictures in ", "");
      assert.equal(readdirSync(dir).length, 47);
      let selected = show, followUp = [];
      if (pictureRepair && pictureQuestions === 2) {
        selected = scenario === "picture-other" ? [show[0]] : scenario === "picture-words" ? [] : [show[1]];
        const same = show.filter(p => !selected.includes(p));
        followUp = [`You asked before: ${scenario === "picture-words" ? "Why is the button grey?" : "Please enlarge the details."}`,
          `These look the same as before: ${same.map(p => p.file).join(", ")}.`];
      }
      assert.equal(spec.title, [heading, ...changes, ...selected.map(p => `- ${p.file} — ${p.caption}`), ...followUp].join("\n"));
      assert.match(heading, pictureRepair || pictureWithdraw || pictureResume || pictureLate ? new RegExp(`pictures-${pictureQuestions}$`) : /pictures-2$/);
      assert(notices().includes(spec.title), "the coordinator sees the same picture names and captions");
      assert.match(notices(), new RegExp(`t3 workflow signal --run run-0 --wait ${name} `));
      assert.doesNotMatch(notices(), /R77-lead-3|extra-0\.png|link\.png/);
    }
    if (pictureWithdraw && pictureQuestions === 1)
      return new Promise(resolve => openQuestions.set(context.getStore().id + "/" + name, resolve));
    if (pictureLate && pictureQuestions === 1) {
      const ownerRun = context.getStore().id;
      const waiting = new Promise(resolve => openQuestions.set(ownerRun + "/" + name, resolve));
      for (let n = 0; n < 100 && !statusOf().done.U2; n++) await new Promise(resolve => setImmediate(resolve));
      assert(statusOf().done.U2, "the owner question released the opening");
      const review = events().find(e => e.unit === "U1" && e.event === "review_asked");
      const key = join(root, "state", "runs", run, review.reviewers[0].key_file);
      const late = join(root, "late.json");
      writeFileSync(late, JSON.stringify({ read: ["U1.txt"], findings: [{ title: "Late mismatch", where: "U1.txt:1",
        failure: "The result is lost", fix: "Keep it", blocks: "requirement", from_fix: false }], earlier: [] }));
      assert.equal(ship("submit", "--key-file", key, late).blocking, 1);
      assert.match(readFileSync(join(root, "signals"), "utf8"), /signal --run run-0 --wait repair-look-1 true/);
      const wake = ownerRun + "/repair-" + name;
      const listener = mail.get(wake);
      if (typeof listener === "function") listener(yes(true)); else mail.set(wake, yes(true));
      return waiting;
    }
    if (pictureRepair && pictureQuestions === 1)
      return yes({ choice: "Answer", reason: scenario === "picture-words" ? "Why is the button grey?" : "Please enlarge the details.", answeredBy: "T3 Connect" });
    if (pictureRepair || pictureWithdraw || pictureResume || pictureLate) return yes({ choice: "Approve", answeredBy: "T3 Connect" });
    for (let n = 0; n < 100 && !statusOf().done.U2; n++) await new Promise(resolve => setImmediate(resolve));
    assert(statusOf().done.U2, "the owner question must free the only opening");
    if (scenario === "pictures-chat" && pictureQuestions === 1) return yes({ choice: "Answer", reason: " " });
    return yes(scenario === "pictures-chat" ? { choice: "Approve", reason: ownerWords, answeredBy: "CLI" } : { choice: "Approve", answeredBy: "T3 Connect" });
  }),
  agent: { try: (name, spec) => timed("agent", name, async () => {
    const row = context.getStore(); row.agents++;
    const thread = spec.thread ?? { threadId: row.id + "-" + name };
    const done = value => ({ outcome: "done", value, thread });
    if (name.startsWith("build-")) {
      assert.match(spec.brief, /one width in one browser/);
      assert.match(spec.brief, /In a repair round, check only the repaired faults/);
      if (wide && name === "build-2") {
        assert.match(spec.brief, /blocking findings in Ship status/);
        assert.match(spec.brief, /R1-lead-1 Mismatch \(U1\.txt:1\)\. Value differs/);
        assert.match(spec.brief, /The wide layout fails/);
      }
      if (!spec.thread) assert.match(spec.title, new RegExp(`^${row.input.unit} build: `));
      if (scenario === "active-builder") return { outcome: "failed", reason: "the agent may still be at work on its thread", thread };
      if (["quota", "unknown-quota"].includes(scenario) && row.input.unit === "U1" && name === "build-1") {
        assert.match(spec.model.model, /sol/);
        return { outcome: "failed", reason: scenario === "quota" ? "Usage limit. Retry in 3000 ms." : "Usage limit reached.", thread };
      }
      if (["quota", "unknown-quota"].includes(scenario) && row.input.unit === "U1") assert.match(spec.model.model, /sonnet/);
      const path = spec.workspace?.worktreePath ?? ship("status", row.input.unit).checkout;
      if (coreCase) {
        const n = Number(name.split("-")[1]);
        if (n > 1 && !(scenario === "core-builder-limit" && n === 3)) assert.equal(spec.thread.threadId, `${row.id}-build-1`);
        if (scenario === "core-builder-limit" && n === 2)
          return { outcome: "failed", reason: "Usage limit. Try again in 20 minutes.", thread };
        if (scenario === "core-builder-limit" && n === 3) {
          assert(!spec.thread);
          assert.equal(spec.model.instanceId, "codex");
        }
        if (n === 1) {
          assert.match(spec.brief, /Build only this core: Store one order with one lock/);
          writeFileSync(join(path, "U1.txt"), "working core with one test\n");
          return done({ state: "core ready", report: "One order is stored under a lock." });
        }
        if (!coreGo && n === 2) {
          assert.match(spec.brief, /Replace your core.*Serialize the writes/s);
          if (coreDisagrees) return done({ state: "decision needed", report: "A lock is simpler than a worker." });
        }
        if (scenario === "core-other" && n === 2 || coreDisagrees && n === 3) {
          if (coreDisagrees) assert.match(spec.brief, /Use one write queue/);
          writeFileSync(join(path, "U1.txt"), "replaced core with one test\n");
          return done({ state: "core ready", report: "One shared path for writes." });
        }
        assert.match(spec.brief, scenario === "core-go" && n === 3 ? /blocking findings/ : /core was approved/);
      }
      if (wideRebase) assert.equal(name, "build-1", "a clean rebase needs only another wide check");
      if (wideTimeout && name === "build-2") assert.match(spec.brief, /wide check was stopped after 1 minute\b/);
      if (wide && name === "build-1") writeFileSync(join(path, "stable.txt"), "Leave this unchanged.\n");
      if (supplemental && name === "build-2") {
        assert.match(spec.brief, /blocking findings in Ship status/);
        assert.equal(ship("status", "U1").blocking[0].id, "R1-security-1");
      }
      const code = wideRebase ? overlapFile.replace("first", "new first") : (scenario === "review-ignored" ? "nothing fixed" : name) + "\n";
      writeFileSync(join(path, row.input.unit + ".txt"), code);
      if (pictureCase && row.input.unit === "U1") {
        const pictures = spec.brief.match(/checkout in (\S+)\./)[1];
        assert(statSync(pictures).isDirectory());
        assert.match(spec.brief, /one picture of each kind, at most five/);
        for (const { file } of show) writeFileSync(join(pictures, file), "fixture");
        for (let i = 0; i < 42; i++) writeFileSync(join(pictures, `extra-${i}.png`), "also available for review");
        if (pictureRepair) {
          if (name !== "build-1" && scenario === "pictures-repair") assert.match(spec.brief, /blocking findings in Ship status/);
          if (name === "build-2" && scenario === "pictures-repair") {
            assert.match(spec.brief, /Please enlarge the details/);
            fakePng(join(pictures, "../pictures-1/details.png"), 90);
          }
          if (name === "build-2" && scenario === "picture-words") assert.match(spec.brief, /Why is the button grey/);
          fakePng(join(pictures, "overview.png"), name === "build-1" ? 30 : scenario === "picture-other" ? 90 : 32);
          fakePng(join(pictures, "details.png"), name === "build-1" || scenario !== "pictures-repair" ? 50 : 90);
          return done({ state: "ready for review", report: pictureReport, changes, show });
        }
        if (pictureWithdraw || pictureResume || pictureLate) {
          if ((pictureWithdraw || pictureLate) && name === "build-2") {
            assert.match(notices(), /picture question was withdrawn/);
            if (pictureLate) assert.match(spec.brief, /Late mismatch/);
            assert(!events().some(e => e.event === "owner_answer" && e.question === "look-1"));
            if (pictureWide) assert.match(spec.brief, /Screen fails at a wide width/);
            for (const p of show) fakePng(join(pictures, p.file), 80);
          }
          return done({ state: "ready for review", report: pictureReport, changes, show });
        }
        if (name === "build-1") {
          symlinkSync("overview.png", join(pictures, "link.png"));
          return done({ state: "ready for review", report: pictureReport, changes, show: [{ ...show[0], file: "link.png" }] });
        }
        assert.match(spec.brief, /Correct the picture selection/);
        return done({ state: "ready for review", report: pictureReport, changes, show });
      }
      if (scenario === "refusal") cli("git", ["add", row.input.unit + ".txt"], path), cli("git", ["rm", "-f", row.input.unit + ".txt"], path);
      if (scenario === "early-word" && row.input.unit === "U1") {
        if (name === "build-1") return done({ state: "contract ready", report: "fixture" });
        if (name === "build-2") {
          assert.match(spec.brief, /Nothing of this unit goes ahead alone/);
          return done({ state: "core ready", report: "fixture" });
        }
      }
      return done({ state: "ready for review", report: "fixture" });
    }
    if (coreCase && /^core-\d+(?:-try-\d+)?$/.test(name)) {
      if (scenario === "core-reader-limit" && name === "core-1")
        return { outcome: "failed", reason: "Usage limit. Try again in 3 days.", thread };
      const recorded = events().filter(e => e.event === "core_reviewed");
      const [, sha] = spec.brief.match(/git diff (\w+)\^/);
      const text = cli("git", ["show", `${sha}:U1.txt`]);
      assert.match(ship("--writer", row.id, "review", "U1").message, /needs a go-on answer/);
      if (recorded.length === 0) {
        assert.equal(spec.model.instanceId, scenario === "core-reader-limit" ? "codex" : "antigravity", "skip Sonnet from the Opus provider");
        assert.equal(text, "working core with one test\n");
      } else {
        assert.equal(spec.thread.threadId, `${row.id}-core-1`);
        assert.equal(text, "replaced core with one test\n");
      }
      if (coreGo || scenario === "core-other" && recorded.length)
        return done({ answer: "go on", reason: scenario === "core-long" ? "Valid. ".repeat(158).trim() : "One shared path serves both callers." });
      return done({ answer: "other way", reason: recorded.length ? "The queue still has two writers." : "Serialize the writes in one worker." });
    }
    if (coreDisagrees && name.startsWith("question-2")) {
      if (name === "question-2") {
        assert.match(spec.brief, /Reader: Serialize the writes.*Builder: A lock is simpler/s);
        return done({ answer: "Use a lock.", reason: "The lock serializes callers." });
      }
      if (name === "question-2-second-1") return done({ agree: false, reason: "The backfill bypasses the lock." });
      if (name === "question-2-reconsider") {
        assert.match(spec.brief, /The backfill bypasses the lock/);
        return done({ answer: "Use one write queue.", reason: "The backfill can use it too." });
      }
      assert.equal(name, "question-2-second-2");
      return done({ agree: true, reason: "All current writers can use the queue." });
    }
    if (name.startsWith("read-")) {
      if (coreCase && /^read-[23]-1-lead$/.test(name)) assert.equal(spec.thread, undefined, "read the full build and repairs fresh");
      if (wideRebase && name === "read-1-1-lead") {
        writeFileSync(join(repo, "U1.txt"), overlapFile.replace("fifth", "new fifth"));
        cli("git", ["add", "U1.txt"]);
        cli("git", ["commit", "--no-verify", "-qm", "Concurrent clean edit to same file"]);
      }
      if (wide && name === "read-1-1-lead") {
        await until(() => existsSync(join(root, "wide-started")));
        assert(!statusOf().done.U1);
        writeFileSync(join(root, "reader-started"), "");
      }
      if (pictureRepair && row.input.unit === "U1" && /^read-[12]-/.test(name))
        await until(() => pictureQuestions >= Number(name.split("-")[1]));
      if (pictureRepair && row.input.unit === "U1" && /^read-[12]-1-lead$/.test(name))
        await until(() => events().some(e => e.event === "owner_answer" && e.question === `look-${name.split("-")[1]}`));
      if (pictureWithdraw && row.input.unit === "U1" && name === "read-1-1-lead")
        await until(() => openQuestions.has(row.id + "/look-1"));
      if (wide && name.startsWith("read-2-")) {
        const brief = readFileSync(spec.brief.match(/Read `([^`]+)`/)[1], "utf8");
        const diff = readFileSync(brief.match(/What changed since the last review:\*\* `([^`]+)`/)[1], "utf8");
        assert.match(diff, /-build-1\n\+build-2/);
        assert.doesNotMatch(diff, /stable\.txt/);
        if (name !== "read-2-3-lead") return done("No result yet.");
        assert.equal(spec.thread, undefined, "a fresh reader uses the same repair diff");
      }
      if (!spec.thread) assert.match(spec.title, new RegExp(`^${row.input.unit} review \\d+: `));
      if (scenario === "worst" && /^read-\d+-1-/.test(name)) return { outcome: "done", value: "omitted", thread };
      if (nearBudget && /^read-(1-1-|2-1-(lead|security|usability)$)/.test(name)) return done("Probes still running.");
      const [, key, file] = spec.brief.match(/--key-file (\S+) (\S+)/);
      const finding = { title: "Mismatch", where: "U1.txt:1", failure: "Value differs", fix: "Keep it", blocks: "requirement", from_fix: false };
      if (scenario === "review-quota") {
        if (name === "read-1-1-lead") return { outcome: "failed", reason: "Usage limit reached. Try again in 3 days.", thread };
        assert.equal(name, "read-1-3-lead");
        assert.equal(spec.thread, undefined);
        assert.match(spec.model.model, /sonnet/);
      }
      if (supplemental && name.startsWith("read-1-")) {
        const role = name.split("-").at(-1);
        assert.match(spec.brief, /Run probes in the foreground/);
        if (name.startsWith("read-1-1-")) {
          if (role === "lead") {
            partialDraft = file;
            writeFileSync(file, JSON.stringify({ read: ["partial.txt"], findings: [] }));
          }
          return done("Probes still running.");
        }
        if (name.startsWith("read-1-2-")) {
          assert.equal(spec.thread.threadId, `${row.id}-read-1-1-${role}`);
          assert.match(spec.brief, /Your result is not in yet/);
          if (role === "security") return done("Still no submission.");
          assert.equal(file, partialDraft);
        } else {
          assert.equal(name, "read-1-3-security");
          assert.equal(spec.thread, undefined);
          const late = key + ".1.draft.json";
          writeFileSync(late, JSON.stringify({ read: ["U1.txt"], findings: [], earlier: [] }));
          assert.equal(ship("submit", "--key-file", key, late).code, 0);
          writeFileSync(file, JSON.stringify({ read: ["U1.txt"], findings: [finding], earlier: [] }));
          assert.equal(ship("submit", "--key-file", key, file).blocking, 1);
          additionalDraft = file;
          return done("The additional finding is on record.");
        }
      }
      if (scenario === "review-retry" && name === "read-2-1-lead") {
        const brief = spec.brief.match(/Read `([^`]+)`/)[1];
        assert.match(readFileSync(brief, "utf8"), /R1-security-1/);
      }
      const closes = scenario === "decision-approve" && name.startsWith("read-4-") || scenario === "review-retry" && name === "read-2-1-lead"
        || wide && name === "read-2-3-lead" || pictureRepair && row.input.unit === "U1" && !name.startsWith("read-1-")
        || scenario === "core-go" && name === "read-3-1-lead" || (pictureWithdraw || pictureLate) && row.input.unit === "U1" && name === "read-2-1-lead";
      const earlier = name.endsWith("-lead") ? ship("status", "U1").blocking.filter(f => f.review < Number(key.match(/-R(\d+)-/)[1]))
        .map(f => ({ id: f.id, closed: closes, why: closes ? "The simpler design fixes it" : "Still reproducible" })) : [];
      const blockedRound = (wide && name === "read-1-1-lead") || (scenario === "pictures-repair" && row.input.unit === "U1" && /^read-[12]-/.test(name))
        || pictureWithdraw && !pictureWide && row.input.unit === "U1" && name === "read-1-1-lead"
        || scenario === "core-go" && name === "read-2-1-lead";
      const findings = scenario === "worst" || blockedRound || disputed && /^read-1-\d-lead$/.test(name) ? [finding] : [];
      writeFileSync(file, JSON.stringify({ read: ["U1.txt"], earlier, findings }));
      const result = ship("submit", "--key-file", key, file);
      assert.equal(result.code, 0, result.message);
      return done("sent");
    }
    if (disputed && name.startsWith("repair-3")) {
      if (name === "repair-3") {
        assert.match(spec.brief, /First ask whether a simpler design meets the requirements/);
        return done({ exit: "change", answer: "Add another view.", reason: "Keep both existing controls." });
      }
      if (name === "repair-3-second-1") return scenario === "decision-unreachable" ? { outcome: "failed", reason: "429 Too Many Requests", thread } :
        done({ agree: false, reason: "Another view duplicates the controls." });
      assert(!nearBudget, "A reconsideration needs room for both agent steps");
      if (name === "repair-3-reconsider") {
        assert.equal(spec.thread.threadId, `${row.id}-repair-3`);
        assert.match(spec.brief, /Another view duplicates the controls/);
        return scenario === "decision-owner" ? done({ owner: "May we remove one view?", answer: "", reason: "Scope has changed." }) :
          done({ exit: "change", answer: "Use one compact view.", reason: "Put both controls in one place." });
      }
      assert.equal(name, "repair-3-second-2");
      assert.equal(spec.thread.threadId, `${row.id}-repair-3-second-1`);
      assert.match(spec.brief, /Use one compact view/);
      return done(scenario === "decision-approve" ? { agree: true, reason: "Both controls still work." } : { agree: false, reason: "The compact view loses the keyboard control." });
    }
    if (/-second-[12]$/.test(name)) return done({ agree: true, reason: "The proposal preserves the plan." });
    if (scenario === "area") {
      const current = readFileSync(join(repo, "plan.md"), "utf8").trimEnd();
      const last = current.split("\n\n").at(-1), u = row.input.area ? (current.match(/^### U/gm).length + 1) : 90;
      return done({ answer: "Repair", reason: "Add the area repair", edit: { before: last, after: last + `\n\n### U${u}. Repair\n**Area:** basics\n\nRepair ${u}.\n` } });
    }
    return done({ answer: "Keep building", reason: "Repair the mismatch", exit: "builder" });
  }) },
};
await import("../../workflows/ship-unit.ts");
await import("../../workflows/ship-build.ts");
const payload = { run, project: repo, lead: "trial", places: 1 };
if (scenario === "held-dispatch") data.set("ship/quota/codex", -1).set("ship/quota/antigravity", Date.now() + 1e9);
if (pictureCase) await start({ name: "ship-unit" }, { ...payload, unit: "U1", builder: "sol" }, { key: `${run}/retry/U1` }).run();
else if (coreCase) await start({ name: "ship-unit" }, { ...payload, unit: "U1", builder: "opus", why: "Difficult locking", reviewers: ["sonnet", "neon", "sol"] }, { key: `${run}/core/U1` }).run();
else await start({ name: "ship-build" }, payload, { key: "start" }).run();
const drain = async () => { while (pending.size) await Promise.all([...pending]); };
await drain();
if (scenario === "old-run") {
  await start({ name: "ship-unit" }, { ...payload, unit: "U1", builder: "sol" }, { key: `${run}/direct/U1` }).run();
  await drain();
  assert.equal(history.at(-1).status, "stopped");
  assert.equal(history.at(-1).agents, 0);
}
if (pictureResume) {
  assert.equal(history[0].status, "stopped");
  const threadId = "run-0-build-1";
  writeFileSync(join(root, `thread-${threadId}.json`), JSON.stringify({ thread: { threadId, worktreePath: ship("status", "U1").checkout } }));
  await start({ name: "ship-unit" }, { ...payload, unit: "U1", builder: "sol" }, { key: `${run}/resume/U1` }).run();
  await drain();
  assert.deepEqual(events().filter(e => e.event === "builder_started").map(e => e.reused), [false, true], "the unit goes on with its own builder");
}
if (scenario === "pause") {
  const build = history[0];
  assert.equal(build.status, "paused");
  assert.equal(build.detail, "Fixture missing unit version\nsecond line");
  const buildNotice = "failed at dispatch. Fixture missing unit version second line";
  execute(build); await drain();
  assert.equal(notices().split(buildNotice).length, 2);
  dispatchError = "Fixture disk is full";
  execute(build); await drain();
  execute(build); await drain();
  assert.equal(notices().split("failed at dispatch. Fixture disk is full").length, 2);
  assert.match(notices(), /T3 tries again by itself/);
  blocked.delete("dispatch");
  writeFileSync(sent + ".fail", "");
  execute(build); await drain();
  const unit = history[1];
  assert.equal(build.status, "completed");
  assert.equal(unit.status, "paused");
  assert.equal(unit.detail, "Fixture unit journal failure");
  assert.doesNotMatch(notices(), /model-build-1/);
  execute(unit); await drain();
  execute(unit); await drain();
  assert.equal(notices().split("U1 failed at model-build-1. Fixture unit journal failure").length, 2);
  blocked.delete("unit");
  execute(unit); await drain();
  assert.equal(unit.status, "completed");
}
const status = statusOf(), units = history.filter(r => r.workflow === "ship-unit");
if (scenario === "area") assert.equal(status.repairs.basics, 2), assert.match(notices(), /Two planned repairs/);
else if (scenario === "old-run") {
  assert(!events().some(e => e.event === "unit_opened"));
  assert.match(notices(), /Upgrade this Ship run/);
}
else if (scenario === "area-no-repair") assert(status.done.U2), assert.equal(history.filter(r => r.workflow === "ship-area").length, 1);
else if (scenario === "active-builder") assert.equal(units[0].agents, 1), assert.match(notices(), /Builder may still be active/);
else if (scenario === "refusal") assert.equal(status.done.U1, undefined), assert.equal(units[0].agents, 1);
else if (coreDisagrees) {
  assert.equal(units[0].status, "stopped");
  assert(!status.done.U1);
  assert.match(notices(), /core has had both looks.*queue still has two writers/s);
  assert(!events().some(e => e.event === "review_asked"));
}
else if (scenario === "review-ignored") {
  assert(!status.done.U1);
  assert.equal(ship("status", "U1").blocking[0].id, "R1-security-1");
} else if (scenario === "decision-owner" || scenario === "decision-unreachable") {
  assert.equal(units[0].status, "stopped");
  assert(!status.done.U1);
  assert.match(notices(), scenario === "decision-owner" ? /Ask the owner\. May we remove one view\?/ : /The second reader could not be reached\. 429 Too Many Requests/);
}
else if (scenario === "worst") assert.equal(units[0].agents, 25);
else if (scenario === "decision-refuse" || nearBudget) {
  assert.equal(units[0].status, "stopped");
  assert.equal(units[0].agents, nearBudget ? 24 : 10);
  assert(!status.done.U1);
  assert.match(notices(), nearBudget ? /Proposed change\. Add another view\./ : /Proposed change\. Use one compact view\./);
  assert.match(notices(), nearBudget ? /Second reader\. Another view duplicates the controls\./ : /Second reader\. The compact view loses the keyboard control\./);
  const [, file] = notices().match(/Read the full decision and replies in (\S+)/);
  const saved = JSON.parse(readFileSync(file, "utf8"));
  assert.deepEqual(saved.turns.map(turn => turn.value.answer ?? turn.value.reason),
    nearBudget ? ["Add another view.", "Another view duplicates the controls."] :
      ["Add another view.", "Another view duplicates the controls.", "Use one compact view.", "The compact view loses the keyboard control."]);
} else assert(status.closed, JSON.stringify({ status, units: units.map(r => [r.input.unit, r.status, r.detail]), notices: notices() }));
if (scenario === "decision-approve") {
  assert.equal(units[0].agents, 12);
  assert.doesNotMatch(notices(), /Read the full decision and replies/);
}
if (scenario === "setup") assert.match(notices(), /could not open.*retry/);
if (pictureCase) {
  assert.equal(pictureQuestions, scenario === "pictures-chat" || pictureRepair || pictureWithdraw || pictureLate ? 2 : 1);
  assert(cli("git", ["show", "-s", "--format=%B", status.done.U1]).includes(pictureReport));
  const record = readFileSync(join(root, "state", "runs", run, "record.jsonl"), "utf8").trim().split("\n")
    .map(line => JSON.parse(line)).find(event => event.event === "owner_answer");
  assert.equal(record.reason, scenario === "pictures-chat" ? ownerWords : scenario === "picture-words" ? "Why is the button grey?"
    : pictureRepair ? "Please enlarge the details." : undefined);
  assert.equal(record.answeredBy, scenario === "pictures-chat" ? "CLI" : "T3 Connect");
  if (scenario === "pictures-chat") assert.match(notices(), /The previous answer could not be saved/);
  if (pictureRepair) {
    const [times] = events().filter(e => e.unit === "U1" && e.event === "unit_times");
    assert.equal(times.minutes.owner, 2);
    assert(!events().some(e => e.owner_wait === "look-2"), "a reply before the readers finish does not park the unit");
  }
  if (pictureWithdraw || pictureLate) assert.equal(notices().split("picture question was withdrawn").length, 2);
  if (pictureResume) assert.equal(events().filter(e => e.event === "owner_answer").length, 1);
}
if (wide) {
  const records = events();
  const wideChecks = records.filter(e => e.event === "check_run" && e.scope === "beside");
  assert.deepEqual(wideChecks.map(e => e.ok), [false, true]);
  assert.deepEqual(readFileSync(join(root, "wide-trees"), "utf8").trim().split("\n"), wideChecks.map(e => e.tree));
  assert.equal(wideChecks[1].tree, cli("git", ["rev-parse", status.done.U1 + "^{tree}"]).trim());
  const timing = records.filter(e => e.event === "unit_times");
  assert.equal(timing.length, 1);
  assert.deepEqual(timing[0].minutes, { build: 2, review: 2, beside: 2, owner: 0, core: 0 });
  assert.deepEqual(timing[0].core_answers, []);
}
if (wideRebase) {
  assert.equal(units[0].agents, 2);
  assert.equal(events().filter(e => e.event === "check_run" && e.scope === "beside" && e.ok).length, 2);
  assert.match(cli("git", ["show", "main:U1.txt"]), /new first[\s\S]*new fifth/);
}
if (wideTimeout) {
  assert(events().some(e => e.event === "check_run" && e.scope === "beside" && e.timed_out));
}
if (coreCase) {
  const expected = coreGo ? ["go on"] : ["other way", coreDisagrees ? "other way" : "go on"];
  assert.deepEqual(events().filter(e => e.event === "core_reviewed").map(e => e.answer), expected);
  const [timing] = events().filter(e => e.event === "unit_times" && e.unit === "U1");
  assert.deepEqual(timing.core_answers, expected);
  assert.equal(timing.minutes.core, expected.length + (scenario === "core-reader-limit" ? 1 : 0));
  assert(units[0].agents <= 25);
}
if (scenario === "review-retry") {
  assert(additionalDraft && existsSync(additionalDraft));
  assert(units[0].names.has("model-build-2"));
  assert(!units[0].names.has("model-build-3"));
}
if (scenario === "review-quota") assert.deepEqual(sleep, []);
if (scenario === "quota") {
  const { quotaDelay } = await import("../../workflows/lib/ship.ts");
  const morning = +new Date(2026, 11, 27, 8);
  assert.deepEqual(sleep, [3000]);
  for (const reason of ["You've hit your limit", "You've hit your session limit", "You've hit your Opus limit", "5-hour limit reached"])
    assert.equal(quotaDelay(reason + " · resets 3pm", morning), 7 * 3600000);
  assert.equal(quotaDelay("Try again in 2 days 3 hours", morning), 51 * 3600000);
  assert.equal(quotaDelay("Try again at 5:14 PM", morning), (9 * 60 + 14) * 60000);
  assert.equal(quotaDelay("You've hit your weekly limit · resets Dec 29, 8pm", morning), -1);
  assert.equal(quotaDelay("Rate limit reached. Try again in 1.242s.", morning), 1242);
  for (const duration of ["5h 12m", "5h12m"]) assert.equal(quotaDelay("Try again in " + duration, morning), 312 * 60000);
  for (const reason of ["429 Too Many Requests", "Model overloaded. Try again in a few moments."]) assert.equal(quotaDelay(reason, morning), 0);
}
if (["unknown-quota", "held-dispatch"].includes(scenario)) assert.match(notices(), /at its account limit with no reset time/);
if (scenario === "held-dispatch") assert.equal(history.find(r => r.workflow === "ship-unit").input.reviewers.at(-1), "neon", "a used-up account reviews last");
