import {
  account, areaFlow, buildFlow, BuildFields, decide, ended, holdAccount, journal, modelNames, noticeFailure, once, queue, resumable,
  runCommand, ship, supportsWorkflow, unitFlow, upgradeRequired,
} from "./lib/ship.ts";
import { join } from "node:path";
import { homedir } from "node:os";

const { workflow, step, start, runs, signal, sleep, stop, title, within } = T3;
const Build = Schema.Struct({ ...BuildFields, tick: Schema.optional(Schema.Boolean) });
const Area = Schema.Struct({ ...BuildFields, area: Schema.NullOr(Schema.String) });
const active = (run: any) => ["running", "waiting", "paused"].includes(run.status);

function push(it: any, branch: string, tip: string) {
  return Effect.gen(function* () {
    const remote = `refs/remotes/origin/${branch}`;
    const from = `refs/heads/${branch}`;
    const scanner = yield* Effect.sync(() => process.env.SHIP_WORKFLOW_GITLEAKS || join(homedir(), "go/bin/gitleaks"));
    for (const [command, args] of [
      ["git", ["fetch", "-q", "origin", `${from}:${remote}`]],
      ["git", ["merge-base", "--is-ancestor", remote, tip]],
      [scanner, ["git", "--no-banner", "--redact", "-c", ".gitleaks.toml", `--log-opts=${remote}..${tip}`, "."]],
      ["git", ["push", "origin", `${tip}:${from}`]],
    ] as [string, string[]][]) {
      const result = yield* runCommand(it.project, 180, command, args);
      if (result.code) return yield* Effect.fail(new Error(`The authorized push stopped at ${command}: ${result.err.slice(-500)}`));
    }
  });
}

const listed = Effect.fn(function* (workflow: string, keyPrefix: string) {
  const found: any[] = [];
  for (let before; ;) {
    const page = yield* runs({ workflow, keyPrefix, limit: 500, before });
    found.push(...page);
    if (page.length < 500) return found;
    before = page.at(-1)?.id;
  }
});

workflow(buildFlow.name, { version: buildFlow.version, payload: Build }, Effect.fn(function* (input, run) {
  const remember = journal(input, run.id);
  const { tick, ...fields } = input;
  const it = { ...fields, places: input.places ?? 4 };
  if (!Number.isInteger(it.places) || it.places < 1 || it.places > 32) return yield* stop("Choose between 1 and 32 open places.");
  yield* title(`Start ready work for ${it.run}`);
  const checked = yield* within(`ship-dispatch/${it.run}`, { limit: 1 }, remember("dispatch", Effect.gen(function* () {
    const status = yield* ship(it, ["status"]);
    if (status.code) return status;
    if (!supportsWorkflow(status)) return { code: 1, message: upgradeRequired };
    if (status.closed) {
      yield* once("finished", it, `Build ${it.run} finished. ${status.closed}.`);
      return status;
    }
    const available = yield* ship(it, ["next"]);
    if (available.code) return available;
    const units = yield* listed(unitFlow.name, `${it.run}/unit/`);
    const occupied = new Set<string>(available.open);
    for (const unit of units.filter(active)) {
      const name = unit.key.split("/").at(-1);
      if (!available.parked.includes(name) && Option.isNone(yield* ended(unit.id).get)) occupied.add(name);
    }
    let room = Math.max(0, Math.min(it.places - occupied.size, available.room - occupied.size + available.open.length));
    for (const [unit, saved] of Object.entries<any>(available.resume_owner)) {
      if (!Option.isNone(yield* ended(saved.writer).get)) continue;
      if (!available.open.includes(unit)) {
        if (!room) continue;
        const opened = yield* ship(it, ["next", unit], saved.writer, 1800);
        if (opened.code) continue;
        occupied.add(unit);
        room--;
      }
      yield* signal({ runId: saved.writer, wait: `slot-${saved.wait}` }, true, { id: `${saved.writer}/slot/${saved.wait}` });
    }
    const now = Date.now(), limit = new Map<string, number>();
    const held = new Set<string>();
    for (const model of modelNames) limit.set(model, Option.getOrUndefined(yield* account(model).get) ?? 0);
    let normal = Object.keys(status.done).length + occupied.size, retryAt = Infinity;
    const usedUp = (model: string) => { const reset = limit.get(model) ?? 0; return reset < 0 || reset > now; };
    if (available.disk_low) yield* once("disk", it, `Build ${it.run} needs free disk space on the checkout filesystem before new units can open.`);
    const ready = available.disk_low ? [] : [...Object.keys(available.resume), ...available.can_start];
    for (const unit of ready) {
      if (!room) break;
      if (occupied.has(unit)) continue;
      const prefix = `${it.run}/unit/${available.resume[unit] ?? "first"}/`;
      const previous = units.filter(u => u.key.startsWith(prefix) && u.key.endsWith(`/${unit}`));
      const failures = yield* Effect.all(previous.map(u => ended(u.id).get));
      const attempts = failures.map(Option.getOrUndefined).filter(f => !f?.startsWith("Opening deferred."));
      if (attempts.length >= 3 || attempts.some(f => f?.startsWith("Opening failed after three attempts"))) continue;
      const planned = available.builders[unit];
      const specified = planned.model.match(/^(neon|sol|sonnet|opus)/)?.[0];
      const builder = specified ?? (planned.size !== null && planned.size <= 150 && !usedUp("neon") ? "neon" : normal++ % 2 ? "sonnet" : "sol");
      const saved = planned.continuation;
      const continuation = saved?.checkout && (specified ? specified === saved.model : saved.model !== "opus")
        && (yield* resumable(it, saved)) ? saved : undefined;
      const selected = continuation?.model ?? builder;
      const reset = limit.get(selected) ?? 0;
      if (reset < 0) { held.add(selected); continue; }
      if (reset > now) { retryAt = Math.min(retryAt, reset); continue; }
      // Reviews take turns between the providers. One that is used up comes last.
      const first = occupied.size % 3, all = ["neon", "sol", "sonnet"];
      const turn = [...all.slice(first), ...all.slice(0, first)];
      const reviewers = [...turn.filter(m => !usedUp(m)), ...turn.filter(usedUp)];
      yield* start(unitFlow, { ...it, reviewers, unit, builder, continuation, why: planned.model.slice(4).replace(/^\s*[:—-]\s*/, ""), look: planned.pictures }, {
        key: `${prefix}${previous.length + 1}/${unit}`,
      });
      occupied.add(unit);
      room--;
    }

    const checks = yield* listed(areaFlow.name, `${it.run}/area/`);
    let checking = false;
    for (const c of checks.filter(active)) if (Option.isNone(yield* ended(c.id).get)) checking = true;
    if (!checking) {
      const due = Object.entries(status.areas).filter(([, state]) => state === "due" || state === "failed").map(([area]) => area);
      const areas = [...due, ...status.step_ready ? [null] : []];
      for (const area of areas) {
        if (status.repair_pending.includes(area ?? "")) continue;
        const prefix = `${it.run}/area/${area ?? "step"}/`;
        const key = `${prefix}${area === null ? status.tip : status.area_revisions[area]}`;
        if (tick && checks.some(c => c.key === key || c.key.startsWith(key + "/"))) continue;
        yield* start(areaFlow, { ...it, area }, { key: tick ? key : `${key}/${run.id}` });
        checking = true;
        break;
      }
    }
    if (!occupied.size && !checking && !held.size && !Number.isFinite(retryAt) && !available.disk_low) {
      const why = status.to_do.map((item: any) => item.what).join(" ");
      yield* once(`stalled/${status.tip}/${available.set_aside.join(",")}`, it,
        `Build ${it.run} has no work running or ready. ${why || available.message}`);
    }
    return { ...status, held: [...held], delay: Number.isFinite(retryAt) ? retryAt - now : 0 };
  })));
  if (checked.code) {
    yield* remember("tell-dispatch", once(`${run.id}/dispatch`, it, checked.message));
    return yield* stop(checked.message);
  }
  if (it.push && (Object.keys(checked.done).length || Object.keys(checked.contracts).length)) {
    const sent = yield* step.try("push", { returns: Schema.Void }, push(it, checked.branch, checked.tip));
    if (sent.outcome === "failed") yield* remember("tell-push", once(`push/${checked.tip}`, it, sent.reason));
  }
  const resets = (checked.held ?? []).map((model: string) => Effect.gen(function* () {
    yield* holdAccount(`dispatch-${model}`, { ...it, workflowId: run.id }, model);
    yield* remember(`dispatch-after-${model}`, queue(it, `${run.id}/reset/${model}`));
  }));
  if (checked.delay) resets.push(Effect.gen(function* () {
    yield* sleep("account-reset", checked.delay);
    yield* remember("dispatch-after-reset", queue(it, `${run.id}/reset`));
  }));
  yield* Effect.all(resets, { concurrency: "unbounded" });
  return checked.message;
}));

workflow(areaFlow.name, {
  version: areaFlow.version, payload: Area,
  onEnd: (it, end) => noticeFailure(it, end.id, "onEnd", Effect.gen(function* () {
    yield* ended(end.id).set(end.reason || end.outcome);
    yield* queue(it, end.id);
    if (end.outcome !== "completed") yield* once(`${end.id}/area-end`, it, `${it.area ?? "Step check"} needs attention. ${end.reason ?? end.outcome}`);
  })),
}, Effect.fn(function* (it, run) {
  const remember = journal(it, run.id);
  yield* title(it.area ? `Check ${it.area}` : "Check the finished step");
  const opened = yield* remember("compatible-run", ship(it, ["status"]));
  if (opened.code || !supportsWorkflow(opened)) return yield* stop(opened.code ? opened.message : upgradeRequired);
  const args = ["area", it.area ?? "--step"];
  let result = yield* remember("check", ship(it, args, undefined, 14400)), waited = 0;
  for (let tries = 1; ; tries++) {
    // T3 began a step again while its first command goes on, or another area is checked: that one records its own result.
    while (result.code === 2 && /already running/.test(result.message) && ++waited <= 60) {
      yield* sleep(`other-check-${waited}`, 240000);
      const now = yield* remember(`other-check-state-${waited}`, ship(it, ["status"]));
      if (it.area && now.areas?.[it.area] === "passed") return `${it.area} passed.`;
      result = yield* remember(`check-again-${waited}`, ship(it, args, undefined, 14400));
    }
    if (tries === 2 || result.code !== 3 && !result.interrupted) break;
    result = yield* remember("try-once-more", ship(it, args, undefined, 14400));
  }
  if (!result.code) return result.message;
  if (result.code !== 3) return yield* stop(result.message);
  const status = yield* remember("repair-count", ship(it, ["status"]));
  if (status.code) return yield* stop(status.message);
  if ((status.repairs[it.area ?? ""] ?? 0) >= 2) return yield* stop(`Two planned repairs have been used. ${result.message}`);
  const choice = yield* decide("repair-area", it, run.id,
    `The ${it.area ? `area ${it.area}` : "step"} check failed twice. ${result.message}
` +
    `Use Ship status and the log at ${result.log} to diagnose it. Add a repair in the affected area. Other units go on meanwhile. If units that are not committed build on the very fault, name them in the repair with **Holds:** U1, U2. Keep all existing requirements. If an operator or owner must act first, ask in plain words.`, true);
  if (!choice?.edit) return yield* stop(choice?.refused || `The check needs an answer or a repair before it can run again. ${result.message}`);
  return choice.reason;
}));
