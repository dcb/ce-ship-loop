import { execFile } from "node:child_process";
import { mkdir, writeFile } from "node:fs/promises";
import { homedir } from "node:os";
import { dirname, join } from "node:path";

const { agent, ask, sleep, start, step, store, wait, withdraw, within } = T3;
export const buildFlow = { name: "ship-build", version: 18 };
export const unitFlow = { name: "ship-unit", version: 18 };
export const areaFlow = { name: "ship-area", version: 15 };
export const upgradeRequired = "Upgrade this Ship run before starting the new workflows.";
export const supportsWorkflow = (status: any) => status.workflow_protocol === 1;
export const Model = Schema.Literals(["neon", "sol", "sonnet", "opus"]);
export const BuildFields = {
  run: Schema.String, project: Schema.String, lead: Schema.String,
  places: Schema.optional(Schema.Number), push: Schema.optional(Schema.Boolean),
};
const Decision = Schema.Struct({
  answer: Schema.String,
  reason: Schema.String,
  owner: Schema.optional(Schema.String),
  edit: Schema.optional(Schema.Struct({ before: Schema.String, after: Schema.String })),
  exit: Schema.optional(Schema.Literals(["cut", "change", "builder", "set-aside"])),
});
const Judgment = Schema.Struct({ agree: Schema.Boolean, reason: Schema.NonEmptyString });
const models = {
  neon: { instanceId: "antigravity", model: "gemini-4-neon", options: [{ id: "thought_level", value: "high" }] },
  sol: { instanceId: "codex", model: "gpt-6.2-sol", options: [{ id: "reasoningEffort", value: "high" }] },
  sonnet: { instanceId: "claude_build", model: "claude-sonnet-5-6", options: [{ id: "effort", value: "high" }] },
  opus: { instanceId: "claude_build", model: "claude-opus-5-6", options: [{ id: "effort", value: "high" }] },
};
export const modelNames = ["neon", "sol", "sonnet", "opus"];
export const provider = (selected: string) => models[selected as keyof typeof models].instanceId;
export const ended = (id: string) => store.entry(`ship/ended/${id}`, Schema.String);
export const Session = Schema.Struct({
  thread: Schema.Struct({ threadId: Schema.String }), model: Model, rounds: Schema.Number, checkout: Schema.String,
});
export const ownBuilder = (it: any) => store.entry(`ship/builder/${it.run}/${it.unit}`, Schema.NullOr(Session));
export const resumable = (it: any, saved: any) => Effect.map(
  runCommand(it.project, 20, "t3", ["thread", "show", saved.thread.threadId, "--messages", "0", "--json"]), shown => {
    try {
      const thread = shown.code ? undefined : JSON.parse(shown.out).thread;
      return thread?.threadId === saved.thread.threadId && thread.worktreePath === saved.checkout && !thread.archived && !thread.activeRunId;
    } catch { return false; } // Start a fresh builder when T3 cannot confirm the session.
  });
export const account = (model: string) => store.entry(`ship/quota/${models[model as keyof typeof models].instanceId}`, Schema.Number);

export function quotaDelay(reason: string, now: number) {
  const usage = /quota|usage limit|usage cap|hit your (?:(?:session|weekly|daily|monthly|opus|sonnet|haiku) )?limit|\b\d+-hour limit|your limit will reset/i.test(reason);
  if (!usage && !/rate.limit|429|too many requests|try again (?:in|at)/i.test(reason)) return 0;
  const fallback = usage ? -1 : 0;
  const reset = reason.match(/20\d{2}-\d\d-\d\dT[\d:.]+(?:Z|[+-]\d\d:\d\d)/)?.[0];
  if (reset) return Math.max(1, Date.parse(reset) - now) || fallback;
  const retry = reason.match(/(?:retry|try again|resets?)[^\d]{0,20}((?:\d+(?:\.\d+)?\s*(?:days?|hours?|minutes?|mins?|seconds?|secs?|ms|[dhms])(?![a-z])[\s,]*)+)/i)?.[1];
  if (retry) return [...retry.matchAll(/([\d.]+)\s*([a-z]+)/gi)].reduce((ms, [, n, unit]) =>
    ms + Number(n) * ({ d: 86400000, h: 3600000, m: 60000, s: 1000, ms: 1 }[unit.toLowerCase() === "ms" ? "ms" : unit[0].toLowerCase()] ?? 0), 0) || fallback;
  const clock = reason.match(/(?:resets?(?: at)?|try again at)\s+(\d{1,2})(?::([0-5]\d))?\s*(am|pm)\b/i);
  if (!clock || +clock[1] < 1 || +clock[1] > 12) return fallback;
  const time = new Date(now);
  time.setHours(+clock[1] % 12 + (clock[3].toLowerCase() === "pm" ? 12 : 0), +(clock[2] || 0), 0, 0);
  if (+time <= now) time.setDate(time.getDate() + 1);
  return +time - now;
}

export function runCommand(cwd: string, seconds: number, command: string, args: string[]) {
  // T3 starts a running step again when a workflow file changes. The signal ends the command of the step before.
  return Effect.promise((signal: AbortSignal) => new Promise<{ code: number; out: string; err: string }>((done) =>
    execFile("timeout", ["-k", "10s", `${seconds}s`, command, ...args], { cwd, signal, maxBuffer: 8 * 1024 * 1024 }, (e, out, err) =>
      done({ code: e ? (typeof e.code === "number" ? e.code : 125) : 0, out, err }),
    ),
  ));
}

export function ship(it: any, args: string[], writer?: string, seconds = 1800) { // opening several checkouts takes minutes, and another command waits for its turn
  return Effect.gen(function* () {
    const command = yield* Effect.sync(() => process.env.SHIP_WORKFLOW_SHIP || "ship");
    const said = yield* runCommand(it.project, seconds, command, ["--run", it.run, "--json", ...(writer ? ["--writer", writer] : []), ...args]);
    try {
      const result = JSON.parse(said.out);
      if (result.code === said.code && typeof result.message === "string") return result;
    } catch { /* Ship may have been interrupted before it wrote its answer. */ }
    return { code: said.code || 125, interrupted: true, message: `Ship did not finish ${args[0]}: ${(said.err || said.out).slice(-600)}` };
  });
}

export const journal = (it: any, id: string) => (name: string, effect: any) =>
  step(name, { returns: Schema.Unknown }, noticeFailure(it, id, name, effect));
export const queue = (it: any, event: string) => {
  const { run, project, lead, places, push } = it;
  return start(buildFlow, { run, project, lead, places, push, tick: true }, { key: `${run}/tick/${event}` });
};
export const artifact = (it: any, id: string, name: string, text?: string) => Effect.promise(async () => {
  const root = process.env.SHIP_STATE || join(homedir(), ".local/state/ship");
  const path = join(root, "workflow-files", encodeURIComponent(it.run), encodeURIComponent(id), name);
  await mkdir(text === undefined ? path : dirname(path), { recursive: true, mode: 0o700 });
  if (text !== undefined) await writeFile(path, text, { mode: 0o600 });
  return path;
});

export function contact(it: any, message: string) {
  return Effect.gen(function* () {
    const sent = yield* runCommand(it.project, 30, "t3", ["thread", "send", it.lead, message]);
    if (sent.code) return yield* Effect.fail(new Error(`The coordinator could not be reached: ${sent.err.slice(-400)}`));
  });
}

export const once = Effect.fn(function* (key: string, it: any, message: string) {
  const sent = store.entry(`ship/notice/${it.run}/${key}`, Schema.Boolean);
  if (Option.isNone(yield* sent.get)) {
    yield* contact(it, message);
    yield* sent.set(true);
  }
  return true;
});

// Where the mend of a GitHub issue stands, as a label on it. A unit from an issue names it in its text; every other unit has none.
const issueStates = ["planned", "in progress", "finished", "question", "enhancement"];
export const issueState = Effect.fn(function* (it: any, text: string, state: string) {
  const [, repo, number] = text.match(/\*\*Issue:\*\* https:\/\/github\.com\/([\w.-]+\/[\w.-]+)\/issues\/(\d+)/) ?? [];
  if (!number) return true;
  const shown = yield* runCommand(it.project, 60, "gh", ["issue", "view", number, "-R", repo, "--json", "labels", "--jq", ".labels[].name"]);
  const old = shown.out.split("\n").filter((l: string) => issueStates.includes(l) && l !== state);
  if (!state && !old.length) return true;
  const set = yield* runCommand(it.project, 60, "gh", ["issue", "edit", number, "-R", repo, ...state ? ["--add-label", state] : [], ...old.flatMap((l: string) => ["--remove-label", l])]);
  if (set.code) yield* once(`issue/${number}/${state}`, it, `Issue ${number} could not be marked "${state}". ${set.err.slice(-300)}`); // the build goes on
  return true;
});

export const noticeFailure = (it: any, id: string, name: string, effect: any) =>
  Effect.onError(effect, (cause: any) => Effect.ignoreCause(Effect.suspend(() => {
    const reason = cause.reasons.find((r: any) => r._tag !== "Interrupt");
    if (!reason) return Effect.void;
    const error = reason.error ?? reason.defect;
    const line = String(error?.message ?? error).replace(/\s+/g, " ").trim().slice(0, 400);
    const work = it.unit ?? (it.area !== undefined ? `${it.area ?? "Step check"} of ${it.run}` : `Build ${it.run}`);
    return once(`${id}/failed/${name}/${line}`, it, `${work} failed at ${name}. ${line}\nT3 tries again by itself. To resume after fixing it, run t3 workflow resume ${id}. A repeat of the same error sends no new message.`);
  })));

const answerCommand = (id: string, wait: string, choice: string) =>
  `Only after the owner has answered in this chat, choose their intended option and put their exact words, JSON-encoded, in reason.
t3 workflow signal --run ${id} --wait ${wait} "$(cat <<'SHIP_ANSWER'\n${JSON.stringify({ choice, reason: "Replace this with the owner's exact words" })}\nSHIP_ANSWER\n)"`;

export const parkOwner = Effect.fn(function* (name: string, it: any, id: string, question: string, keepReview = false) {
  if (!it.unit || it.places === undefined) return true;
  const parked = yield* ship(it, ["review", it.unit, "--exit", "set-aside", "--reason", question, "--owner-wait", name,
    ...keepReview ? ["--keep-review"] : []], id, 1800);
  if (keepReview && parked.code) return yield* Effect.fail(new Error(parked.message));
  if (parked.needs_repair) return false;
  if (parked.code) return false;
  yield* queue(it, `${id}/park/${name}`);
  return true;
});

const questionState = (id: string, name: string) => store.entry(`ship/question/${id}/${name}`,
  Schema.Struct({ repair: Schema.Boolean, wait: Schema.optional(Schema.String) }));
const withdrawnNotice = (it: any, id: string, name: string) => once(`${id}/withdrawn/${name}`, it,
  `${it.unit} needs repairs. The picture question was withdrawn.`);

export const withdrawPicture = Effect.fn(function* (it: any, id: string, name: string) {
  const remember = journal(it, id);
  const control = questionState(id, name);
  // An ask may be registering or may already have an answer. Ship waits only for that handoff.
  for (let attempt = 1; attempt <= 30; attempt++) {
    const finished = yield* remember(`withdraw-${name}-${attempt}`, Effect.gen(function* () {
      const state = yield* control.update(old => ({ ...Option.getOrUndefined(old), repair: true }));
      const active = Option.getOrUndefined(state)?.wait;
      return !active || (yield* withdraw({ run: id, name: active, reason: "The unit needs repairs." })) === "withdrawn";
    }));
    if (finished) return;
    if (attempt < 30) yield* sleep(`withdraw-handoff-${name}-${attempt}`, "1 second");
  }
  return yield* remember(`withdraw-${name}-failed`, Effect.fail(new Error("The picture question could not be withdrawn.")));
});

export const askOwner = Effect.fn(function* (name: string, it: any, id: string, question: string, pictures?: any) {
  const remember = journal(it, id);
  const control = pictures ? questionState(id, name) : null;
  const timeout = yield* remember(`ask-start-${name}`, Effect.gen(function* () {
    if (!pictures && !(yield* parkOwner(name, it, id, question))) return "";
    return process.env.SHIP_WORKFLOW_OWNER_TIMEOUT || "2 days";
  }));
  if (!timeout) return null;
  let why = "";
  for (let attempt = 1; ; attempt++) {
    const waitName = attempt === 1 ? name : `${name}-retry-${attempt}`;
    const told = yield* remember(`tell-${waitName}`, Effect.gen(function* () {
      if (control && Option.getOrUndefined(yield* control.get)?.repair) return false;
      yield* once(`${id}/question/${waitName}`, it,
        `${it.unit ?? it.run} needs an owner decision. ${question}\n${why}${answerCommand(id, waitName, pictures ? "Approve" : "Answer")}\n${pictures ? "Approve, Answer with a change, or Set aside." : "Answer or Set aside."}`);
      if (!control) return true;
      const state = yield* control.update(old => Option.getOrUndefined(old)?.repair ? { repair: true } : { repair: false, wait: waitName });
      if (!Option.getOrUndefined(state)?.repair) return true;
      yield* withdrawnNotice(it, id, name);
      return false;
    }));
    if (!told) return null;
    const reply = yield* ask(waitName, {
      title: question, timeout, choices: [...pictures ? ["Approve"] : [], { value: "Answer", requireReason: true }, "Set aside"],
    });
    if (control) yield* remember(`close-${waitName}`, Effect.gen(function* () {
      const state = yield* control.update(old => ({ repair: Option.getOrUndefined(old)?.repair ?? false }));
      if (Option.isNone(reply) && Option.getOrUndefined(state)?.repair) yield* withdrawnNotice(it, id, name);
      return true;
    }));
    if (Option.isNone(reply)) return null;
    const answer = reply.value;
    const saved = yield* remember(`ask-answer-${waitName}`, Effect.gen(function* () {
      const file = yield* artifact(it, id, `${waitName}.answer`, JSON.stringify({ ...answer, question: name, pictures }));
      const receipt = yield* ship(it, ["next", ...it.unit ? [it.unit] : [], "--owner-answer", file], id);
      if (receipt.interrupted) return yield* Effect.fail(new Error(receipt.message));
      if (!pictures && !receipt.code && receipt.parked && answer.choice !== "Set aside") yield* queue(it, `${id}/answer/${name}`);
      return receipt;
    }));
    if (saved.code) { why = `The previous answer could not be saved. ${saved.message}\n`; continue; }
    if (!pictures && saved.parked && answer.choice !== "Set aside" && Option.isNone(yield* wait(`slot-${name}`, { returns: Schema.Boolean }))) return null;
    return { ...answer, parked: saved.parked };
  }
});

export const holdAccount = (name: string, it: any, selected: string) => within(`ship-quota/${models[selected as keyof typeof models].instanceId}`, { limit: 1 },
  Effect.gen(function* () {
    const remember = journal(it, it.workflowId);
    if (!(yield* remember(`quota-held-${name}`, Effect.map(account(selected).get, v => Option.getOrUndefined(v) === -1)))) return;
    const question = `${selected} is at its account limit with no reset time. Confirm when this account is ready.`;
    for (let n = 1; ; n++) {
      const waitName = `quota-reset-${name}-${n}`;
      yield* remember(`tell-${waitName}`, once(`quota/${it.workflowId}/${waitName}`, it, `${question}\n${answerCommand(it.workflowId, waitName, "Account reset")}`));
      if (Option.isNone(yield* ask(waitName, { title: question, choices: ["Account reset"] }))) continue;
      yield* remember(`quota-release-${name}`, Effect.map(account(selected).update(old => Option.getOrUndefined(old) === -1 ? 0 : Option.getOrUndefined(old)), () => true));
      return;
    }
  }),
);

export function agentRun(name: string, it: any, selected: string, spec: any) {
  if (it.agentBudget && ++it.agentBudget.count > 25) {
    return Effect.sync(() => ({ outcome: "failed", reason: "The unit reached 25 agent steps." }));
  }
  return Effect.gen(function* () {
    const remember = journal(it, it.workflowId);
    const trial = yield* remember(`model-${name}`, Effect.gen(function* () {
      const now = Date.now();
      const reset = Option.getOrUndefined(yield* account(selected).get) ?? 0;
      return { delay: Math.max(0, reset - now), held: reset === -1, model: process.env.SHIP_WORKFLOW_TRIAL_MODEL || "",
        timeout: process.env.SHIP_WORKFLOW_TRIAL_AGENT_TIMEOUT || "" };
    }));
    const core = name.startsWith("core-"), reviewer = core || name.startsWith("read-");
    if (reviewer && (trial.held || trial.delay)) return { outcome: "failed", reason: `${selected} is at its account limit.`, reset: true };
    if (trial.held) yield* holdAccount(`before-${name}`, it, selected);
    if (trial.delay) yield* sleep(`quota-wait-${name}`, trial.delay);
    const { thread, title, ...briefing } = spec;
    const place = thread ? { thread } : {
      project: it.project, runtimeMode: "full-access", title: title ?? `${it.unit ?? it.area ?? "Step check"} decision: ${name}`,
      ...(it.checkout ? { workspace: { type: "existing_worktree", worktreePath: it.checkout } } : {}),
      model: trial.model && !core ? { instanceId: provider("sonnet"), model: trial.model } : models[selected as keyof typeof models],
    };
    const timeout = trial.timeout && name.startsWith("build-") ? { timeout: trial.timeout } : {};
    const built = yield* within("ship-agents", { limit: 28 }, agent.try(name, { ...place, ...briefing, ...timeout }));
    if (built.outcome !== "failed") return built;
    const reset = yield* remember(`quota-result-${name}`, Effect.gen(function* () {
      const now = Date.now(), delay = quotaDelay(built.reason, now);
      if (!delay) return 0;
      const until = delay < 0 ? -1 : now + delay;
      yield* account(selected).update(old => until < 0 ? -1 : Math.max(until, Option.getOrUndefined(old) ?? 0));
      return until;
    }));
    if (reset < 0 && !reviewer) yield* holdAccount(`after-${name}`, it, selected);
    return { ...built, reset };
  });
}

export const decide = Effect.fn(function* (name: string, it: any, id: string, question: string, sensitive: boolean) {
  it = { ...it, workflowId: id };
  const remember = journal(it, id);
  const brief = `Resolve this build question in ${it.project}. Read only the current plan and relevant code. Make no changes, start no agents and never answer the owner's questions.
Scope, spending, outside access, deletion, publishing and the first page of a new kind are the owner's. Put the question in "owner" if it needs the owner's decision.
Return "answer" for the builder and "reason" for the record. An edit gives verbatim "before" text occurring once in the plan and "after" text replacing it. Keep approved requirements. For a split, move tests and dependencies too.
Decide for what comes up in use, with the smallest change that does it. A case that needs absurd sizes, dozens of what people have two of, or an operator acting against the documents is no reason for a rule, a function, a test or a split: say in the answer that it is left as it is.
Choose "exit" only if offered, or set-aside if the unit needs to stop.\n\n${question}`;
  const spec = { brief, returns: Decision, timeout: "15 minutes" };
  let proposer = "opus", result = yield* agentRun(name, it, proposer, spec);
  if (result.outcome === "failed" && result.reset) result = yield* agentRun(`${name}-quota-retry`, it, proposer = "neon", spec);
  if (result.outcome === "failed") return null;
  let choice = result.value;
  let authorization = "";
  if (choice.owner) {
    const answer = yield* askOwner(`owner-${name}`, it, id, choice.owner);
    if (answer?.choice !== "Answer") return null;
    authorization = answer.reason;
    proposer = "opus";
    result = yield* agentRun(`${name}-answered`, it, proposer, { ...spec,
      brief: `${brief}\nThe owner's answer was: ${authorization}\nUse that exact authorization. If it does not settle the question, set the unit aside.`,
    });
    if (result.outcome === "failed" || result.value.owner) return null;
    choice = result.value;
  }
  if (sensitive || choice.edit || choice.exit === "cut" || choice.exit === "change") {
    const turns = [result];
    let check, objection = "";
    for (let round = 1; round <= 2; round++) {
      check = yield* agentRun(`${name}-second-${round}`, it, "sol", {
        thread: check?.thread, returns: Judgment, timeout: "15 minutes",
        brief: `Read the plan and relevant code. Make no changes and never answer an owner question. Does this decision preserve the approved requirements, existing data, shared contracts and verbatim owner answer? Object only to what can really happen in use, and not because something could be more complete. Return agree and reason. If agree=false, explain what must change.\n${question}\n${JSON.stringify(choice)}\nOwner answer: ${authorization || "(none)"}`,
      });
      turns.push(check);
      if (check.value?.agree) break;
      objection = check.value?.reason ?? [objection, check.reason].filter(Boolean).join(" ");
      if (round === 2 || check.outcome === "failed" || it.agentBudget?.count > 23) break;
      result = yield* agentRun(`${name}-reconsider`, it, proposer, { ...spec, thread: result.thread,
        brief: `${brief}\nYour proposal: ${JSON.stringify(choice)}\nThe other reader refused it: ${objection}\nReconsider once. Keep this exact owner authorization: ${authorization || "(none)"}` });
      turns.push(result);
      if (result.outcome === "failed" || result.value.owner) break;
      choice = result.value;
    }
    if (!check?.value?.agree) {
      const file = yield* remember(`disagreement-${name}`, artifact(it, id, `${name}-disagreement.json`, JSON.stringify({ question, authorization, turns }, null, 2)));
      const short = (text: string) => text.replace(/\s+/g, " ").trim().slice(0, 320);
      const owner = result.value?.owner ? `Ask the owner. ${result.value.owner}\n` : "";
      return yield* T3.stop(`${owner}Proposed ${choice.exit ?? "decision"}. ${short(choice.answer || choice.reason)}\n${check?.outcome === "failed" ? "The second reader could not be reached." : "Second reader."} ${short(objection)}\nRead the full decision and replies in ${file}`);
    }
  }
  if (choice.edit) {
    const amended = yield* remember(`plan-${name}`, Effect.gen(function* () {
      const status = yield* ship(it, ["status"]);
      if (status.code) return status;
      const file = yield* artifact(it, id, `${name}.json`, JSON.stringify(choice.edit));
      const message = yield* artifact(it, id, `${name}.msg`, choice.reason.trim() + "\n");
      return yield* ship(it, ["commit", "--lead", "--reason", choice.reason, "--message-file", message, "--plan-edit", file, ...it.unit ? ["--plan-unit", it.unit] : ["--repair-area", it.area ?? ""], "--", join(it.project, status.plan)], undefined, 900);
    }));
    if (amended.code) return { ...choice, edit: undefined, refused: amended.message };
  }
  return { ...choice, authorization };
});
