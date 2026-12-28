import { readFile } from "node:fs/promises";
import { basename, dirname, join } from "node:path";
import { isDeepStrictEqual } from "node:util";
import {
  agentRun, artifact, askOwner, BuildFields, decide, ended, issueState, journal, Model, noticeFailure, once, ownBuilder, parkOwner, provider, queue, resumable, Session, ship, unitFlow,
  runCommand, supportsWorkflow, upgradeRequired, withdrawPicture,
} from "./lib/ship.ts";

const { workflow, signal, stop, title, wait } = T3;
const Unit = Schema.Struct({
  ...BuildFields, unit: Schema.String, builder: Model, why: Schema.optional(Schema.String),
  reviewers: Schema.optional(Schema.Array(Model)), look: Schema.optional(Schema.Boolean),
  continuation: Schema.optional(Session),
});
const OwnerLine = Schema.String.check(Schema.isMaxLength(120), Schema.isPattern(/^[^\s\u0000-\u001f\u007f][^\u0000-\u001f\u007f\u2028\u2029]*$/));
const Report = Schema.Struct({
  state: Schema.Literals(["core ready", "contract ready", "ready for review", "decision needed", "blocked"]),
  report: Schema.String,
  show: Schema.optional(Schema.Array(Schema.Struct({ file: OwnerLine, caption: OwnerLine })).check(Schema.isMaxLength(5))),
  changes: Schema.optional(Schema.Array(OwnerLine).check(Schema.isMaxLength(3))),
});
const CoreAnswer = Schema.Struct({ answer: Schema.Literals(["go on", "other way"]), reason: Schema.NonEmptyString });

const draft = (key: string, attempt: number) => `${key}.${attempt === 3 ? 2 : 1}.draft.json`;
const stillWorking = (turn: any) => turn?.outcome === "failed" && /turn could not be stopped|agent may still be at work/i.test(turn.reason);
async function reviewFindings(path: string) {
  try {
    const findings = JSON.parse(await readFile(path, "utf8"))?.findings ?? [];
    return Array.isArray(findings) ? findings : undefined;
  } catch (error) { return error.code === "ENOENT" ? null : undefined; }
}

async function unsubmittedDrafts(key: string) {
  const result = join(dirname(key), "../results", basename(key));
  const accepted = (await Promise.all([result + ".json", result + "-extra.json"].map(reviewFindings)))
    .filter(Array.isArray).flat();
  const candidates = [draft(key, 1), draft(key, 3)];
  const findings = await Promise.all(candidates.map(reviewFindings));
  return candidates.filter((_, i) => {
    const pending = findings[i];
    return pending === undefined || pending?.some(finding => !accepted.some(saved => isDeepStrictEqual(finding, saved)));
  });
}

function minutes(steps: any[], pattern: RegExp, end: number) {
  const spans = steps.filter(s => pattern.test(s.name) && s.startedAt)
    .map(s => [Date.parse(s.startedAt), s.endedAt ? Date.parse(s.endedAt) : end])
    .sort(([a], [b]) => a - b);
  let total = 0, through = 0;
  for (const [start, finish] of spans) {
    total += Math.max(0, finish - Math.max(start, through));
    through = Math.max(through, finish);
  }
  return Math.round(total / 600) / 100;
}

const finish = (it: any, end: any) => noticeFailure(it, end.id, "onEnd", Effect.gen(function* () {
  const status = yield* ship(it, ["status", it.unit]);
  if (status.interrupted || status.code) return yield* Effect.fail(new Error(status.message)); // T3 tries again and the coordinator is told
  if (!supportsWorkflow(status)) return;
  const reason = end.reason || end.outcome;
  if (status.state !== "committed") {
    const afterArea = reason.startsWith("Waiting for ") ? ["--after-area"] : [];
    const aside = yield* ship(it, ["review", it.unit, "--exit", "set-aside", "--reason", reason, ...afterArea], end.id, 1800);
    if (aside.interrupted) return yield* Effect.fail(new Error(aside.message));
  }
  yield* issueState(it, JSON.stringify(status), status.state === "committed" ? "finished" : "planned");
  yield* ended(end.id).set(reason);
  if (it.places !== undefined) yield* queue(it, end.id);
  if (status.state !== "committed")
    yield* once(`${end.id}/unit-end`, it, `${it.unit} needs attention. ${reason} See its Ship status before taking it up.`);
  const shown = yield* runCommand(it.project, 30, "t3", ["workflow", "show", end.id, "--json"]);
  if (shown.code) return yield* Effect.fail(new Error(shown.err || "The workflow's times could not be read."));
  const { steps } = JSON.parse(shown.out), now = Date.now();
  const times = {
    build: minutes(steps, /^build-\d+$/, now),
    review: minutes(steps, /^read-\d+/, now),
    core: minutes(steps, /^core-\d+/, now),
    beside: minutes(steps, /^beside-(?:rebase-)?\d+$/, now),
    owner: minutes(steps.filter(s => s.kind === "ask"), /^(look-\d+|owner-)/, now),
  };
  const file = yield* artifact(it, end.id, "times.json", JSON.stringify(times));
  const recorded = yield* ship(it, ["status", it.unit, "--unit-times", file], end.id);
  if (recorded.code) return yield* Effect.fail(new Error(recorded.message));
}));

workflow(unitFlow.name, { version: unitFlow.version, payload: Unit, onEnd: finish }, Effect.fn(function* (input, run) {
  const remember = journal(input, run.id);
  yield* title(`${input.unit} of ${input.run}`);
  const status = yield* remember("compatible-run", ship(input, ["status"]));
  if (status.code || !supportsWorkflow(status)) return yield* stop(status.code ? status.message : upgradeRequired);
  const order = input.reviewers ?? ["neon", "sol", "sonnet"];
  if (!order.some(m => m !== input.builder) || (input.builder === "opus" && !input.why?.trim()))
    return yield* stop("Choose an independent reviewer and give a reason for Opus.");
  let opened;
  for (let attempt = 1; attempt <= 3; attempt++) {
    opened = yield* remember(`open-${attempt}`, ship(input, ["next", input.unit, ...input.continuation ? ["--continue-builder"] : []], run.id, 1800));
    if (!opened.code) break;
    if (opened.deferred || opened.disk_low) return yield* stop(`Opening deferred. ${opened.message}`);
    if (opened.occupied) return yield* stop(opened.message);
    if (attempt === 1 && opened.code === 2) {
      yield* remember("tell-setup", once(`${run.id}/setup`, input, `${input.unit} could not open. Ship will retry. ${opened.message}`));
    }
  }
  if (opened.code) return yield* stop(`Opening failed after three attempts. ${opened.message}`);
  yield* remember("issue-in-progress", issueState(input, opened.text, "in progress"));
  const it = { ...input, look: opened.pictures || input.look, checkout: opened.checkout, agentBudget: { count: 0 }, workflowId: run.id };
  const command = yield* remember("ship-path", Effect.sync(() => process.env.SHIP_WORKFLOW_SHIP || "ship"));
  const firstBrief = `You build ${it.unit} of ${it.run}. The unit checkout is ${it.checkout}. Work only there and start no agents.
Read ${opened.instructions}/ship-builder/SKILL.md. Use ${command} --run ${it.run} status ${it.unit}. The workflow opens, reviews and commits. Never answer an owner question.
Report a question or external blockage as "decision needed" or "blocked". Submit the paths, checks and outcome when done.
${opened.text}\n${JSON.stringify(opened.requirements)}${opened.aside ? `\nWhy this unit was set aside: ${opened.aside}` : ""}`;
  // A unit that is taken up again goes on with its own builder, which knows the work in the checkout.
  const own = yield* remember("own-builder", Effect.gen(function* () {
    const saved = Option.getOrNull(yield* ownBuilder(it).get);
    return saved?.checkout === it.checkout && saved.model === it.builder && (yield* resumable(it, saved)) ? saved : null;
  }));
  const prior = it.continuation?.checkout === it.checkout ? it.continuation : own ?? undefined;
  const coreBrief = `Build only this core: ${opened.core_first}. Write the types, how the parts connect, the hardest piece working, and one test that shows it. Leave edge cases, texts and polish for later. Report "core ready".`;
  let corePending = !!opened.core_first && opened.core_last?.answer !== "go on", coreReply = opened.core_last?.reason ?? "";
  let coreReader: any, coreModel = "", keepBuilder = false;
  if (corePending && opened.core_last?.round >= 2) return yield* stop(`The core has had both looks. The coordinator decides. ${coreReply}`);
  let thread: any = prior?.thread, builder = prior?.model ?? it.builder, sessionRounds = prior?.rounds ?? 0;
  let resumed = !!prior, reused = false, switched = false, authorization = "";
  let message = corePending ? [firstBrief, coreReply && `Replace the previous core. ${coreReply}`, coreBrief].filter(Boolean).join("\n") : firstBrief;
  let rounds = 0, questions = 0, splits = 0, repairs = 0, endedTurns = 0, reviewRepairs = 0, landedContract = false;
  const replace = () => {
    builder = builder === "sol" ? "sonnet" : "sol";
    thread = undefined;
    sessionRounds = 0;
    switched = true;
    message = `${firstBrief}\nContinue the work already in the checkout. ${message}`;
  };
  const choose = (name: string, reason: string, sensitive = true) => decide(name, it, run.id,
    `Unit ${it.unit}. Read its plan and Ship status.\n${reason}`, sensitive);
  const started = (n: number, reuse: boolean) =>
    remember(`builder-started-${n}`, ship(it, ["next", it.unit, "--builder-reused", reuse ? "yes" : "no"], run.id));

  for (let n = 1; rounds < 6 && it.agentBudget.count < 25; n++) {
    if (!thread) {
      const receipt = yield* started(n, false);
      if (receipt.code) return yield* stop(receipt.message);
    }
    const pictures = it.look ? yield* remember(`pictures-path-${n}`, artifact(it, run.id, `pictures-${n}`)) : "";
    const built = yield* agentRun(`build-${n}`, it, builder, {
      thread, brief: `${message}\nUse only ${it.checkout}. Never commit. Test only what you changed at one width in one browser. Run the focused checks at most once at the end and only after a change. In a repair round, check only the repaired faults. The workflow runs wide tests.\n${authorization}${pictures ? `\nFor a ready screen put pictures of this exact checkout in ${pictures}. In show, choose one picture of each kind, at most five, with its file name (file) and a plain sentence about what it shows (caption).
In changes, give up to three plain sentences on what changed and what differs from the drawing. Keep each caption and sentence within 120 characters and use everyday words without finding or error codes. Leave the other pictures in the same folder and put technical details in report.` : ""}`,
      title: `${it.unit} build: ${opened.title}`, returns: Report, timeout: "2 hours", quiet: "15 minutes",
    });
    if (stillWorking(built)) return yield* stop(`Builder may still be active. ${built.reason}`);
    if (keepBuilder && (built.outcome === "failed" || built.thread?.threadId !== thread.threadId))
      return yield* stop("The builder's core session could not continue. The coordinator decides how to take it up.");
    if (resumed) {
      resumed = false;
      reused = built.thread?.threadId === thread.threadId;
      if (built.outcome !== "failed" || reused) {
        const receipt = yield* started(n, reused);
        if (receipt.code) return yield* stop(receipt.message);
      }
      if (built.outcome === "failed" && !built.thread && !built.reset) {
        thread = undefined;
        builder = it.builder;
        sessionRounds = 0;
        continue;
      }
    }
    if (built.outcome === "failed") {
      yield* remember(`own-builder-gone-${n}`, Effect.as(ownBuilder(it).set(null), true));
      if (!built.reset && ++endedTurns === 2) return yield* stop(`The builder twice ended without a result. ${built.reason}`);
      replace();
      continue;
    }
    thread = built.thread;
    if (!corePending) rounds++;
    sessionRounds++;
    if (thread?.threadId) yield* remember(`own-builder-${n}`, Effect.as(ownBuilder(it).set({
      thread: { threadId: thread.threadId }, model: builder, rounds: sessionRounds, checkout: it.checkout }), true));
    const report = built.value.report;
    if (built.value.state === "blocked" || built.value.state === "decision needed") {
      if (++questions > 2) return yield* stop("Two decisions have already been requested. The builder still needs an answer.");
      const choice = yield* choose(`question-${n}`, corePending && coreReply ? `Settle the disagreement about the core before the rest is built.\nReader: ${coreReply}\nBuilder: ${report}` : report);
      if (!choice || choice.refused || choice.exit === "set-aside") return yield* stop(choice?.refused || `The question is unresolved. ${report}`);
      if (choice.authorization) authorization = `Follow this verbatim owner decision: ${choice.authorization}`;
      message = corePending ? `${choice.answer}\n${coreBrief}` : choice.answer;
      continue;
    }

    // The plan says what goes ahead alone, and not the builder's word for it.
    const ahead = built.value.state === "core ready" ? corePending
      : built.value.state !== "contract ready" || corePending || !landedContract && (opened.contract_only || /^\*\*Contract first:\*\* *yes/m.test(opened.text));
    if (!ahead) {
      message = `Nothing of this unit goes ahead alone${landedContract || opened.core_first ? " any more" : ""}. Finish all of it with its tests, then report "ready for review".`;
      continue;
    }

    if (corePending) {
      if (built.value.state !== "core ready" || !thread) return yield* stop("The plan and the core-ready report must agree before the build can continue.");
      const builderProvider = (yield* remember(`core-trial-${n}`, Effect.sync(() => process.env.SHIP_WORKFLOW_TRIAL_MODEL || ""))) ? provider("sonnet") : provider(builder);
      const eligible = order.filter(model => provider(model) !== builderProvider);
      if (!eligible.length) return yield* stop("The core needs a reader from another provider.");
      const candidate = yield* remember(`core-tree-${n}`, ship(it, ["review", it.unit, "--core"], run.id));
      if (candidate.code) return yield* stop(candidate.message);
      const priorReader = eligible.includes(coreModel) ? coreReader?.thread : undefined;
      const readers = priorReader ? [coreModel, ...eligible.filter(model => model !== coreModel)] : eligible;
      for (const [attempt, model] of readers.entries()) {
        const name = attempt ? `core-${n}-try-${attempt + 1}` : `core-${n}`;
        coreReader = yield* agentRun(name, it, model, {
          thread: attempt === 0 ? priorReader : undefined,
          returns: CoreAnswer,
          timeout: "15 minutes",
          title: `${it.unit} core review ${candidate.round}`,
          brief: `Read the working core with git diff ${candidate.change}^ ${candidate.change} in ${it.checkout}. No edits, agents or owner answers.
Is this the right way for the unit, and is there a simpler one? Ignore edge cases, style and unfinished parts. Answer "go on" or "other way" and give what and why in at most 150 words.
${candidate.text}\nBuilder report: ${report}\nPrior core answer: ${coreReply}`,
        });
        coreModel = model;
        if (coreReader.outcome !== "failed" || !coreReader.reset || stillWorking(coreReader)) break;
      }
      if (coreReader.outcome === "failed") return yield* stop(`The core reader could not answer. ${coreReader.reason}`);
      const saved = yield* remember(`core-answer-${n}`, Effect.gen(function* () {
        const { core, round, tree, plan } = candidate;
        const file = yield* artifact(it, run.id, `core-${n}.json`, JSON.stringify({ core, round, tree, plan, ...coreReader.value }));
        return yield* ship(it, ["review", it.unit, "--core", file], run.id);
      }));
      if (saved.code) return yield* stop(saved.message);
      coreReply = coreReader.value.reason;
      corePending = coreReader.value.answer === "other way";
      if (corePending && candidate.round === 2) return yield* stop(`The core has had both looks. The coordinator decides. ${coreReply}`);
      message = corePending ? `Replace your core with this approach. If you disagree, report "decision needed" before editing. ${coreReply}\n${coreBrief}`
        : `The core was approved. Build the rest of the unit. ${coreReply}`;
      keepBuilder = corePending;
      continue;
    }

    keepBuilder = false;
    const contract = built.value.state === "contract ready" || opened.contract_only;
    const options = contract ? ["--contract"] : [];
    const pictureNeeded = it.look && !contract;
    const pictureBase = pictureNeeded
      ? yield* remember(`picture-base-${n}`, runCommand(it.checkout, 30, "git", ["rev-parse", "HEAD"])) : null;
    if (pictureBase?.code) return yield* stop("Could not read the base commit for the pictures.");
    const checkReview = () => ship(it, ["review", it.unit, "--check",
      ...(pictureBase ? ["--sync", "--tree", pictureBase.out.trim()] : [])], run.id, 1800);
    const checked = yield* remember(`check-${n}`, checkReview());
    if (checked.code === 1 && checked.lines > checked.max_lines) {
      if (++splits > 1) return yield* stop(checked.message);
      const choice = yield* choose(`split-${n}`, `${checked.message} Add the second part as a new unit with its requirements and dependencies.`);
      if (!choice?.edit) return yield* stop(choice?.refused || checked.message);
      message = choice.answer;
      continue;
    }
    if (checked.code) {
      if (checked.code !== 3 || ++reviewRepairs > 2) return yield* stop(checked.message);
      message = checked.message;
      continue;
    }
    if (checked.pictures_changed && pictureNeeded) {
      message = "Ship moved your change to the integration tip. Take new pictures of the resulting checkout and report ready again.";
      continue;
    }

    const ticket = `${run.id}/${n}`;
    const review = () => ship(it, ["review", it.unit, ...options, "--ticket", ticket, "--tree", checked.tree], run.id);
    let due = yield* remember(`review-${n}`, review());
    if (due.code && !due.offered?.length && !due.findings?.length && !due.waiting?.length)
      due = yield* remember(`review-retry-${n}`, review());
    const models = order.filter(model => model !== builder), reviewing = !due.code;
    if (!due.code && !models.length) return yield* stop("No independent reviewer remains after the builder changed.");
    const show = built.value.show ?? [];
    const selection = reviewing && pictureNeeded && checked.integrated ? yield* remember(`picture-selection-${n}`, Effect.gen(function* () {
      const file = yield* artifact(it, run.id, `picture-selection-${n}.json`, JSON.stringify({ folder: pictures, show }));
      return yield* ship(it, ["review", it.unit, "--pictures", file], run.id);
    })) : null;
    const priorWish = selection?.prior?.choice === "Answer" ? selection.prior.reason : "";
    let question = "";
    if (selection && !selection.code && (selection.changed.length || selection.removed.length || priorWish)) {
      const lines = [`Review these pictures in ${pictures}`, ...(built.value.changes ?? [])];
      lines.push(...selection.changed.map(p => `- ${p.file} — ${p.caption}`));
      lines.push(...selection.removed.map(file => `${file} is no longer in the selection.`));
      if (priorWish) {
        lines.push(`You asked before: ${priorWish.trim().replace(/\s+/g, " ")}`);
        if (selection.unchanged.length) lines.push(`These look the same as before: ${selection.unchanged.join(", ")}.`);
      }
      question = lines.join("\n");
    }
    const readers = Effect.gen(function* () {
      let pending = due.code ? [] : due.reviewers, state = due;
      const turns = new Map();
      for (let attempt = 1; pending.length && attempt <= 3; attempt++) {
        const readers = pending.filter((r: any) => attempt === 2 ? turns.get(r.role)?.thread && !turns.get(r.role).reset : !stillWorking(turns.get(r.role)));
        const model = attempt === 3 ? models[1] ?? models[0] : models[0];
        const results = yield* Effect.all(readers.map((reader: any) =>
          agentRun(`read-${n}-${attempt}-${reader.role}`, it, model, {
            thread: attempt === 2 ? turns.get(reader.role).thread : undefined,
            brief: `${attempt === 2 ? "Your result is not in yet. Finish your running probes and submit. " : ""}Read \`${reader.brief}\`. Do not edit the checkout or answer owner questions. Run probes in the foreground. Save your result at ${draft(reader.key_file, attempt)} in place of the path in the review brief.
Submit with:\n${command} --run ${it.run} submit --key-file ${reader.key_file} ${draft(reader.key_file, attempt)}\nEnd the turn only after submitting. If refused, keep the draft, correct any mistakes, and report a refusal you cannot fix. ${authorization}`,
            title: `${it.unit} review ${due.review}: ${reader.role}`, timeout: "20 minutes", quiet: "5 minutes",
          })), { concurrency: 4 });
        readers.forEach((r: any, i: number) => turns.set(r.role, results[i]));
        state = yield* remember(`results-${n}-${attempt}`, ship(it, ["status", it.unit]));
        if (state.code) return { state, problem: state.message };
        pending = pending.filter((reader: any) => state.pending[due.review]?.includes(reader.role));
      }
      const extra = due.code ? [] : yield* remember(`review-drafts-${n}`, Effect.promise(async () => {
        const paths = await Promise.all(due.reviewers.map(({ key_file: key }: any) => unsubmittedDrafts(key)));
        return paths.flat();
      }));
      if (extra.length) return { state, problem: `Check these unsubmitted review drafts before taking up the unit.\n${extra.join("\n")}` };
      if (pending.length) return { state, problem: `The review needs follow-up. ${pending.map(r => turns.get(r.role)?.reason).filter(Boolean).join(" ")}` };
      return { state, problem: "" };
    });
    const checkBeside = (tree: string, minutes: number) =>
      ship(it, ["review", it.unit, "--beside", "--tree", tree], run.id, minutes * 60 + 1800);
    const check = reviewing && checked.beside ? remember(`beside-${n}`, checkBeside(checked.tree, checked.beside_minutes))
      : Effect.sync(() => ({ code: 0, message: "" }));
    const questionName = `look-${n}`;
    const work = Effect.gen(function* () {
      const [reading, wide] = yield* Effect.all([readers, check], { concurrency: 2 });
      let state = question && !reading.problem
        ? yield* remember(`picture-results-${n}`, ship(it, ["status", it.unit])) : reading.state;
      let blocking = contract ? state.contract_blocking : state.blocking;
      let problem = reading.problem || (question && state.code ? state.message : "");
      let repairing = !!(problem || wide.code || blocking?.length);
      if (question && !repairing) {
        const parked = yield* remember(`park-picture-${n}`, parkOwner(questionName, it, run.id, question, true));
        if (!parked) {
          state = yield* remember(`park-findings-${n}`, ship(it, ["status", it.unit]));
          blocking = state.blocking;
          if (state.code) problem = state.message;
          repairing = true;
        }
      }
      if (question && repairing) yield* withdrawPicture(it, run.id, questionName);
      return { state, wide, blocking, problem, repairing };
    });
    const wakeName = `repair-${questionName}`;
    const look = question ? Effect.gen(function* () {
      const answer = yield* askOwner(questionName, it, run.id, question, { folder: pictures, show, digests: selection.digests });
      yield* remember(`answered-${n}`, signal({ runId: run.id, wait: wakeName }, false, { id: `${run.id}/answered/${n}` }));
      return answer;
    }) : Effect.sync(() => null);
    const lateRepair = question ? Effect.gen(function* () {
      const needed = Option.getOrUndefined(yield* wait(wakeName, { returns: Schema.Boolean }));
      if (needed) yield* withdrawPicture(it, run.id, questionName);
      return !!needed;
    }) : Effect.sync(() => false);
    const [checkedWork, reply, late] = yield* Effect.all([work, look, lateRepair], { concurrency: 3 });
    const { wide, problem, repairing } = checkedWork;
    let { state, blocking } = checkedWork;
    if (problem) return yield* stop([problem, wide.code && wide.message].filter(Boolean).join("\n"));
    if (wide.code && wide.code !== 3) return yield* stop(wide.message);
    if (reply?.choice === "Set aside" || (question && !reply && !repairing && !late))
      return yield* stop("The picture decision was left open.");
    const resume = question && (yield* remember(`resume-picture-${n}`, Effect.gen(function* () {
      let parked = reply?.parked;
      if (late && !parked) {
        const receipt = yield* ship(it, ["next", it.unit, "--owner-repair", questionName], run.id);
        if (receipt.code) return yield* Effect.fail(new Error(receipt.message));
        parked = receipt.parked;
      }
      if (parked) yield* queue(it, `${run.id}/answer/${questionName}`);
      return !!parked;
    })));
    if (resume && Option.isNone(yield* wait(`slot-${questionName}`, { returns: Schema.Boolean })))
      return yield* stop("The unit could not return to the queue.");
    if (late) {
      state = yield* remember(`late-findings-${n}`, ship(it, ["status", it.unit]));
      if (state.code) return yield* stop(state.message);
      blocking = state.blocking;
    }
    const answer = reply ?? selection?.prior;
    const pictureFeedback = selection?.code ? `Correct the picture selection. ${selection.message}`
      : answer?.choice === "Answer" ? `Change the screen and take new pictures. ${answer.reason}` : "";
    const feedback = [wide.code && wide.message, pictureFeedback].filter(Boolean).join("\n");
    if (due.code || blocking?.length) {
      if (!due.code && contract && ++reviewRepairs > 2) return yield* stop(state.message);
      if (state.offered?.length && (due.code ? !state.offered.includes("set-aside") : !contract)) {
        const choice = yield* choose(`repair-${n}`, `${state.message}\nFirst ask whether a simpler design meets the requirements before adding to the one that failed. Choose from: ${state.offered.join(", ")}.`, checked.sensitive);
        if (!choice?.exit || choice.exit === "set-aside" || !state.offered.includes(choice.exit) || choice.refused) return yield* stop(choice?.refused || state.message);
        const exit = yield* remember(`exit-${n}`, ship(it, ["review", it.unit, "--exit", choice.exit, "--reason", choice.reason], run.id));
        if (exit.code) return yield* stop(exit.message);
        message = choice.answer;
        if (choice.exit === "builder") replace();
      } else if (!due.code) message = ["Read and repair the blocking findings in Ship status.",
        ...blocking.map(f => `- ${f.id} ${f.title} (${f.where}). ${f.failure}`)].join("\n");
      else if (due.findings?.length) message = due.message;
      else return yield* stop(due.message);
      if (feedback) message += "\n" + feedback;
      continue;
    }

    if (feedback) { message = feedback; continue; }
    const approved = pictureNeeded ? (checked.integrated && answer?.choice === "Approve" ? checked.integrated : "unapproved") : "";
    const session = !switched && sessionRounds <= 3 && thread?.threadId
      ? ["--builder-session", thread.threadId, builder, String(sessionRounds)] : [];
    const file = yield* remember(`message-${n}`, artifact(it, run.id, `commit-${n}.msg`, `${it.unit}: ${opened.title}\n\n${report}\n`));
    const land = (tree = checked.tree) => ship(it, ["commit", it.unit, ...options, "--message-file", file, "--review-tree", tree,
      ...approved ? ["--pictured-tree", approved] : [],
      ...!contract || opened.contract_only ? session : []], run.id, 5400);
    let result = yield* remember(`land-${n}`, land());
    if (result.beside) {
      const refreshed = yield* remember(`check-rebase-${n}`, checkReview());
      if (refreshed.code) {
        message = refreshed.message;
        continue;
      }
      if (refreshed.pictures_changed && pictureNeeded) {
        message = "Ship moved your change to the integration tip. Take new pictures of the resulting checkout and report ready again.";
        continue;
      }
      if (refreshed.beside) {
        result = yield* remember(`beside-rebase-${n}`, checkBeside(refreshed.tree, refreshed.beside_minutes));
        if (result.code) {
          message = result.message;
          continue;
        }
      }
      result = yield* remember(`land-after-beside-${n}`, land(refreshed.tree));
    }
    const fixable = (r: any) => r.conflicts || r.findings?.length || r.pictures_changed || r.beside || r.kind;
    if (result.code === 3 && !repairs || result.code && !result.held_by && !fixable(result) && result.code !== 3) {
      result = yield* remember(`land-retry-${n}`, land());
    }
    if (!result.code) {
      if (!contract || opened.contract_only) return { message: result.message, builder_reused: reused };
      landedContract = true;
      if (it.places !== undefined) yield* remember(`contract-${n}`, queue(it, ticket));
      message = "The contract landed. Build the remainder.";
      continue;
    }
    if (result.held_by) return yield* stop(`Waiting for ${result.held_by}. ${result.message}`);
    if (result.code === 3 || fixable(result)) {
      message = [result.message, result.log && `Read the failed check log at ${result.log}.`].filter(Boolean).join("\n");
      if (result.code === 3 && ++repairs > 2) {
        const choice = yield* choose(`commit-repair-${n}`, `The commit check still fails after two repairs. ${message} First ask whether a simpler design meets the requirements before adding to the one that failed. Decide what the coordinator needs. No more builder repair rounds.`);
        return yield* stop(choice?.refused || choice?.answer || result.message);
      }
      continue;
    }
    return yield* stop(result.message);
  }
  return yield* stop("The unit reached its limit of six build rounds or 25 agent steps. The checkout is kept.");
}));
