// In-browser stand-in for the studio API (mock mode). Same interface as the HTTP client, with a small
// simulator so the live view, the queue and the job-driven screens behave like the real thing.
import type { Api, JobRef } from "../api";
import { ApiError } from "../errors";
import { LABEL_REASONS, LABEL_REASON_TEXT } from "../../lib/labels";
import { STAGES, type AdjustKind, type BrandEntry, type ClipCandidate, type CutAnswer, type Job, type JobStatus, type OwnerLabel, type Project, type ProjectSummary, type ReviewLink, type ReviewNote, type SseEvent, type Stage } from "../types";
import { parseNotes } from "../../lib/notes";
import { validateAdjust } from "../../lib/adjust";
import { BRANDS, COSTS, HEALTH, LAB, LIBRARIES, PACKAGE, SETTINGS, makeProjects, makeTimeline } from "./fixtures";

const clone = <T>(x: T): T => structuredClone(x);
const wait = (ms = 120) => new Promise((r) => setTimeout(r, ms));
const SKIP = new Set(["broll", "reference"]);
const TICK_MS = 2600;

export function createMockApi(opts: { engineDown?: boolean } = {}): Api {
  const projects = new Map<string, Project>(makeProjects().map((p) => [p.id, p]));
  const brands: BrandEntry[] = clone(BRANDS);
  let settings = clone(SETTINGS);
  // Review links: one sample note on the hold project, so the Revise inbox has something to show.
  const links = new Map<string, ReviewLink[]>();
  let templates: Record<string, Record<string, unknown>> = {};
  const clientNotes = new Map<string, ReviewNote[]>([
    ["glow-serum-testimonial", [{ at: Date.now() / 1000 - 3600, link: "mockLink", name: "Priya (DearMa)", text: "0:12 spell the brand DearMa\nlove the ending" }]],
  ]);
  const subs =new Map<string, Set<(ev: SseEvent) => void>>();
  let timer: ReturnType<typeof setInterval> | null = null;
  let jobSeq = 100;
  const listenPairs = new Map<string, { id: string; prompt: string; A: string; B: string; done: boolean }[]>();
  const ownerLabels = new Map<string, OwnerLabel>();
  const cutSnippets = [1, 2, 3].map((n) => ({ id: `gold-a:0${n}`, project: "gold-a", file: `gold-a/0${n}.mp4` }));
  const cutVotes = new Map<string, CutAnswer>();

  const now = () => Date.now() / 1000;
  const makeJob = (project: string, kind: string, label: string, status: JobStatus = "running"): Job => ({
    id: `j${(++jobSeq).toString(16)}`,
    project,
    kind,
    status,
    label,
    created: now(),
    started: status === "running" ? now() : null,
    finished: null,
    est_gb: 2.5,
    returncode: null,
  });
  const job = (project = "_lab", kind = "eval", label = ""): JobRef => ({ job: makeJob(project, kind, label) });
  const emit = (id: string, ev: SseEvent) => subs.get(id)?.forEach((fn) => fn(clone(ev)));
  const must = (id: string) => {
    const p = projects.get(id);
    if (!p) throw new ApiError(404, `No project “${id}”.`);
    return p;
  };
  async function guard() {
    await wait();
    if (opts.engineDown) throw new ApiError(0, "Engine is not running.");
  }
  const touch = (p: Project) => (p.updated = new Date().toISOString());
  const running = () => [...projects.values()].filter((p) => p.status === "running");

  function setStage(p: Project, name: string, status: Stage["status"], error?: string) {
    const s = p.stages.find((x) => x.name === name)!;
    const now = Date.now() / 1000;
    s.status = status;
    if (status === "running") (s.started = now), (s.finished = null), delete s.error;
    if (status === "done" || status === "failed") s.finished = now;
    if (error) s.error = error;
    emit(p.id, { type: "stage", data: clone(s) });
  }

  function addDecisions(p: Project, stage: string) {
    const src = makeProjects().find((x) => x.id === "glow-serum-testimonial")!.decisions;
    const kind = stage === "story" ? "story" : stage === "finish" ? "finish" : stage === "qa" ? "qa" : null;
    if (!kind) return;
    for (const d of src.filter((x) => x.kind === kind || (kind === "qa" && x.kind === "review"))) {
      const nd = { ...d, at: Date.now() / 1000 };
      p.decisions.push(nd);
      p.cost_usd = +(p.cost_usd + (d.cost_usd ?? 0)).toFixed(3);
      emit(p.id, { type: "decision", data: nd });
    }
  }

  function finish(p: Project) {
    const ref = makeProjects().find((x) => x.id === "founder-story-cut-1")!;
    Object.assign(p, {
      status: "sendable",
      verdict: "sendable",
      stage: null,
      progress: 1,
      duration_s: 38.4,
      verdict_detail: clone(ref.verdict_detail),
      review: clone(ref.review),
      versions: [{ n: 1, created: new Date().toISOString(), label: "Original edit", reply: "", cost_usd: null }],
    });
    emit(p.id, { type: "done", data: { status: "sendable", job: "done", kind: "run" } });
    emit(p.id, { type: "snapshot", data: clone(p) });
  }

  function startQueued() {
    const limit = settings.max_jobs;
    for (const p of projects.values()) {
      if (running().length >= limit) return;
      if (p.status !== "queued") continue;
      p.status = "running";
      p.stages.forEach((s) => (s.status = "pending"));
      p.stage = "ingest";
      setStage(p, "ingest", "running");
      emit(p.id, { type: "snapshot", data: clone(p) });
    }
  }

  function tick() {
    for (const p of running()) {
      if (!subs.get(p.id)?.size) continue; // only animate what someone is watching
      const i = p.stages.findIndex((s) => s.status === "running");
      if (i === -1) continue;
      const cur = p.stages[i];
      setStage(p, cur.name, "done");
      addDecisions(p, cur.name);
      let j = i + 1;
      while (j < STAGES.length && SKIP.has(STAGES[j])) setStage(p, STAGES[j++], "skipped");
      p.progress = j / STAGES.length;
      if (j >= STAGES.length) {
        finish(p);
        startQueued();
        continue;
      }
      p.stage = STAGES[j];
      setStage(p, STAGES[j], "running");
      touch(p);
    }
  }

  function ensureTicker() {
    const watching = [...subs.values()].some((s) => s.size > 0);
    if (watching && !timer) timer = setInterval(tick, TICK_MS);
    if (!watching && timer) clearInterval(timer), (timer = null);
  }

  /** Re-render simulation for proof / revise / adjust / notes jobs (no stage animation). */
  /** Like the API: `job` running → `job` done → `done` → a fresh `snapshot`. */
  function laterJob(p: Project, kind: string, label: string, after: () => void, ms = 1800): JobRef {
    const ref = job(p.id, kind, label);
    emit(p.id, { type: "job", data: { id: ref.job.id, kind, status: "running", label } });
    setTimeout(() => {
      after();
      touch(p);
      emit(p.id, { type: "job", data: { id: ref.job.id, kind, status: "done", label } });
      emit(p.id, { type: "done", data: { status: p.status, job: "done", kind } });
      emit(p.id, { type: "snapshot", data: clone(p) });
    }, ms);
    return ref;
  }

  function addVersion(p: Project, label: string, reply: string, cost: number | null) {
    const n = (p.versions.at(-1)?.n ?? 0) + 1;
    p.versions.push({ n, created: new Date().toISOString(), label, reply, cost_usd: cost });
    p.cost_usd = +(p.cost_usd + (cost ?? 0)).toFixed(3);
    if (label.startsWith("Revision") || label === "Client notes") p.decisions.push({ at: now(), kind: "revision", title: label, detail: reply, knowledge: [] });
    return n;
  }

  const summary = (p: Project): ProjectSummary => {
    const { id, name, created, updated, status, stage, progress, duration_s, cost_usd, verdict, needs_attention, thumb, client, delivered_at } = p;
    return { id, name, created, updated, status, stage, progress, duration_s, cost_usd, verdict, needs_attention, thumb, client, delivered_at };
  };

  return {
    mode: "mock",
    async health() {
      await guard();
      const h = clone(HEALTH);
      h.jobs = { running: running().length, queued: [...projects.values()].filter((p) => p.status === "queued").length, limit: settings.max_jobs };
      return h;
    },
    async jobs() {
      await guard();
      const all = [...projects.values()];
      const toJob = (p: Project): Job => ({ ...makeJob(p.id, "run", "Edit", p.status === "running" ? "running" : "queued"), id: `job-${p.id}` });
      return { running: all.filter((p) => p.status === "running").map(toJob), queued: all.filter((p) => p.status === "queued").map(toJob) };
    },
    async projects() {
      await guard();
      return [...projects.values()].map(summary);
    },
    async project(id) {
      await guard();
      return clone(must(id));
    },
    async createProject(input, onProgress) {
      await guard();
      if (!input.name.trim()) throw new ApiError(400, "Project name is required.");
      if (!input.brief.language) throw new ApiError(400, "language is required: choose en, hi, hinglish (the spoken language is never auto-detected)", { field: "language" });
      const total = input.files.reduce((a, f) => a + f.size, 0) || 1;
      for (let k = 1; k <= 10; k++) {
        await wait(90);
        onProgress?.((total * k) / 10, total);
      }
      const id = input.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") + "-" + (++jobSeq).toString(36);
      const slotFree = running().length < settings.max_jobs;
      const p: Project = {
        id,
        name: input.name,
        client: input.brief.client ?? null,
        created: new Date().toISOString(),
        updated: new Date().toISOString(),
        status: slotFree ? "running" : "queued",
        stage: slotFree ? "ingest" : null,
        progress: 0,
        duration_s: null,
        cost_usd: 0,
        verdict: null,
        needs_attention: [],
        thumb: null,
        delivered_at: null,
        kind: input.mode === "long" ? "source" : "reel",
        ...(input.story_checkin ? { status: "awaiting_story" as const, needs_attention: ["check the story"] } : {}),
        brief: input.brief as unknown as Record<string, unknown>,
        brand: input.brand ?? null,
        stages: STAGES.map((name, i) => ({ name, status: slotFree ? (i === 0 ? "running" : "pending") : "queued", started: slotFree && i === 0 ? Date.now() / 1000 : null, finished: null, meta: {} })),
        decisions: [],
        verdict_detail: null,
        proof: [],
        review: null,
        media: { sheets: [], cut_strips: [], variants: [] },
        versions: [],
        calls: [],
        platform_notes: [],
        eta_s: null,
      };
      projects.set(id, p);
      return { id, job: makeJob(id, "run", "Edit", slotFree ? "running" : "queued") };
    },
    async deleteProject(id) {
      await guard();
      must(id);
      projects.delete(id);
    },
    async updateProject(id, patch) {
      await guard();
      const p = must(id);
      if (patch.name !== undefined) {
        if (!patch.name.trim() || patch.name.length > 120) throw new ApiError(400, "a project name (1–120 characters) is required");
        p.name = patch.name.trim();
      }
      if (patch.client !== undefined) p.client = patch.client?.trim() || null;
      touch(p);
    },
    async templates() {
      await guard();
      return clone(templates);
    },
    async saveTemplates(all) {
      await guard();
      templates = clone(all);
      return clone(templates);
    },
    async choosePreview(id, option) {
      await guard();
      const p = must(id);
      if (!p.preview?.options[option]) throw new ApiError(400, `option ${option} is not available`);
      p.preview = { ...p.preview, chosen: option };
      p.status = "running";
      p.needs_attention = [];
      touch(p);
      return job(id, "run", `Edit with look ${option}`);
    },
    async fetchStarterPacks() {
      await guard();
      return job("_library", "assets_fetch", "Get the starter packs");
    },
    async retry(id, stage) {
      await guard();
      const p = must(id);
      const failed = p.stages.find((s) => s.status === "failed");
      const name = stage ?? failed?.name;
      if (!name) throw new ApiError(400, "Nothing to retry.");
      p.status = "running";
      p.stage = name;
      p.needs_attention = [];
      setStage(p, name, "running");
      touch(p);
      return job(p.id, "retry", stage ? `Retry from ${stage}` : "Resume");
    },
    async cancel(id) {
      await guard();
      const p = must(id);
      const s = p.stages.find((x) => x.status === "running");
      if (s) setStage(p, s.name, "failed", "Cancelled by you. Press Retry to resume from this stage.");
      p.status = "failed";
      p.needs_attention = ["cancelled — resume"];
      emit(id, { type: "done", data: { status: "failed", job: "cancelled", kind: "run" } });
    },
    async timeline(id) {
      await guard();
      must(id);
      return makeTimeline();
    },
    async revise(id, request) {
      await guard();
      const p = must(id);
      if (!request.trim()) throw new ApiError(400, "Type what you want changed.");
      return laterJob(p, "revise", `Revision: ${request.trim().slice(0, 80)}`, () => {
        const reply = /hook/i.test(request)
          ? "Shortened the hook to 2.6 s by cutting the breath before “then I tried”; the hook title now ends with the line."
          : `Applied: ${request.trim()} — changed the finish plan only; the story order is unchanged.`;
        const n = addVersion(p, `Revision: “${request.trim().slice(0, 120)}”`, reply, 0.088);
        emit(id, { type: "revision", data: { reply, request: request.trim(), version: n } });
      }, 2600);
    },
    async notesPreview(id, text) {
      await guard();
      must(id);
      const tl = makeTimeline();
      const fps = 30;
      const parsed = parseNotes(text);
      const anchored = parsed.notes.map((n) => {
        if (n.t === null) return `(whole reel) ${n.text}`;
        const f = Math.round(n.t * fps);
        const clip = tl.timeline.video.find((c) => c.at_f <= f && f < c.at_f + c.dur_f);
        if (!clip) return `at ${n.t.toFixed(2)}s (after the end) ${n.text}`;
        const page = tl.timeline.captions?.pages.find((pg) => pg.start_f <= f && f < pg.end_f);
        const caption = page ? `, caption on screen “${page.words.map((w) => w.text).join(" ")}”` : "";
        return `at ${n.t.toFixed(2)}s — item ${clip.src.item}${caption}: ${n.text}`;
      });
      return { anchored, notes: parsed.notes.map((n) => ({ t: n.t, text: n.text })), unreadable: [] };
    },
    async notesApply(id, text) {
      await guard();
      const p = must(id);
      const { notes } = parseNotes(text);
      if (!notes.length) throw new ApiError(400, "No readable notes to apply.");
      return laterJob(p, "notes", "Client notes", () => {
        const reply = `Applied ${notes.length} client note${notes.length > 1 ? "s" : ""} in one revision.`;
        const n = addVersion(p, "Client notes", reply, 0.104);
        emit(id, { type: "revision", data: { reply, request: text, version: n } });
      }, 2600);
    },
    async proof(id, words) {
      await guard();
      const p = must(id);
      const known = new Map(p.proof.map((w) => [w.i, w.text]));
      const bad = words.filter((w) => !known.has(w.i)).map((w) => w.i);
      if (bad.length) throw new ApiError(400, "these words are not on the proof list", { error: "these words are not on the proof list", detail: bad });
      return laterJob(p, "proof", `Proof: ${words.length} word(s)`, () => {
        const done = new Set(words.map((w) => w.i));
        p.proof = p.proof.filter((w) => !done.has(w.i));
        if (p.verdict_detail) {
          const g = p.verdict_detail.gates.find((x) => x.name === "proof_words");
          if (g && !p.proof.length) (g.status = "pass"), (g.detail = "all caption words confirmed");
          p.verdict_detail.reasons = p.verdict_detail.reasons.filter((r) => !/Dioma|misspelt|proof_words/.test(r) || p.proof.some((w) => w.text === "Dioma"));
          if (!p.verdict_detail.reasons.length) {
            p.verdict_detail.verdict = "sendable";
            p.verdict = "sendable";
            p.status = "sendable";
          }
        }
        if (p.review) p.review.issues = p.review.issues.filter((x) => x.category !== "captions" || p.proof.some((w) => w.text === "Dioma"));
        p.needs_attention = p.proof.length ? [`${p.proof.length} proof word${p.proof.length > 1 ? "s" : ""}`] : [];
        const said = words.map((w) => (!w.text.trim() || w.text.trim() === known.get(w.i) ? `“${known.get(w.i)}” confirmed` : `“${known.get(w.i)}” → “${w.text.trim()}”`));
        addVersion(p, "Caption fix", `Caption words: ${said.join(", ")}`, 0);
      });
    },
    async adjust(id, kind: AdjustKind, value) {
      await guard();
      const p = must(id);
      const issues = validateAdjust(kind, value, { families: LIBRARIES.caption_families.map((f) => f.id), tracks: LIBRARIES.music.map((m) => m.id) });
      if (issues.length) throw new ApiError(422, "the engine's validator refused this change", { error: "the engine's validator refused this change", issues });
      const show = typeof value === "boolean" ? (value ? "off" : "on") : value && typeof value === "object" ? `${(value as { key: string }).key} ${(value as { value: string }).value}` : String(value);
      const change = `${kind.replace(/_/g, " ")} → ${show}`;
      return laterJob(p, "adjust", `Manual: ${change}`, () => {
        addVersion(p, "Manual", change, 0);
      });
    },
    async versions(id) {
      await guard();
      return clone(must(id).versions);
    },
    async restore(id, n) {
      await guard();
      const p = must(id);
      if (n === p.versions.at(-1)?.n) throw new ApiError(400, `version ${n} is the current version`);
      return laterJob(p, "restore", `Restore version ${n}`, () => addVersion(p, `Restored v${n}`, `Restored version ${n} as the current reel.`, 0));
    },
    async deliver(id) {
      await guard();
      return laterJob(must(id), "deliver", "Deliver", () => undefined, 900);
    },
    async packageListing(id) {
      await guard();
      must(id);
      return clone(PACKAGE);
    },
    async markDelivered(id) {
      await guard();
      const p = must(id);
      p.delivered_at = new Date().toISOString();
      touch(p);
    },
    async reviewLinks(id) {
      await guard();
      const p = must(id);
      const t = now();
      const list = (links.get(id) ?? []).map((l) => ({ ...l, state: l.state === "revoked" ? l.state : l.expires <= t ? ("expired" as const) : ("active" as const) }));
      return { links: clone(list), notes: clone(clientNotes.get(id) ?? []), ready: !!p.media.final };
    },
    async postCopy(id) {
      await guard();
      const p = must(id);
      if (!p.media.final) throw new ApiError(404, "no post copy yet");
      return {
        ig_caption: `Most people get this wrong about ${p.name.toLowerCase()}.\n\nSave this for later and tell me your take below.\n\n#shortform #creatortips`,
        first_comment: "What would you add?",
        hashtags: ["shortform", "creatortips"],
        yt_title: `${p.name}: the part nobody explains`,
        yt_description: "The one idea from this reel, in under a minute.\n\nFollow for more.",
        credits: [],
        status: "ok",
        problems: [],
      };
    },
    async createReviewLink(id, hours) {
      await guard();
      const p = must(id);
      if (!p.media.final) throw new ApiError(409, "no review copy yet");
      const lid = `mock${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`.slice(0, 28).padEnd(28, "x");
      const l: ReviewLink = { id: lid, path: `/r/${lid}`, created: now(), expires: now() + hours * 3600, state: "active", notes: 0 };
      links.set(id, [l, ...(links.get(id) ?? [])]);
      return clone(l);
    },
    async revokeReviewLink(id, linkId) {
      await guard();
      const l = (links.get(id) ?? []).find((x) => x.id === linkId);
      if (!l) throw new ApiError(404, "no such link");
      l.state = "revoked";
    },
    async label(id, sendable, reasons, note) {
      await guard();
      must(id);
      ownerLabels.set(id, { sendable, reasons: [...reasons], note });
    },
    async ownerLabel(id) {
      await guard();
      must(id);
      return { label: clone(ownerLabels.get(id) ?? null), reasons: [...LABEL_REASONS], reason_text: { ...LABEL_REASON_TEXT } };
    },
    async clientStyle(client) {
      await guard();
      const mine = [...projects.values()].filter((p) => p.client && p.client.toLowerCase() === client.toLowerCase() && p.delivered_at);
      return {
        client,
        profile: mine.length ? { reels: mine.length, caption_family: "bold_pop", look: "warm", cuts_per_min: 21, length_s: 38, music_mood: "upbeat",
                                 hook_title: "card", recurring_settings: [{ kind: "music_gain_db", value: -20, reels: 2 }] } : null,
        reels: mine.map((p) => ({ id: p.id, name: p.name, why: "delivered", has_video: true })),
      };
    },
    async checkin(id) {
      await guard();
      const p = must(id);
      if (p.status !== "awaiting_story") throw new ApiError(404, "this edit has no story check-in");
      return {
        status: "open", summary: "Save first, spend what is left", genre: "genre.tutorial",
        hook: { item: "k01", text: "Most people save what is left after spending." },
        lines: [
          { id: "k01", beat: "hook", seconds: 3.2, text: "Most people save what is left after spending." },
          { id: "k02", beat: "setup", seconds: 9.4, text: "When I got my first salary of twenty-five thousand, I spent it all in the first week…" },
          { id: "k03", beat: "payoff", seconds: 4.1, text: "Flip it: save first, then spend what is left." },
        ],
        total_s: 16.7, left_out: [{ seg_id: "s007", seconds: 6.2, text: "Anyway, coming back to the point…" }],
        questions: [
          { id: "q1", kind: "hook", text: "Open with “Flip it: save first, then spend what is left.” instead?", why: "the payoff" },
          { id: "q2", kind: "drop", text: "Drop this 9 s line: “When I got my first salary…”?", why: "long lines slow a reel down" },
        ],
        warnings: [],
      };
    },
    async answerCheckin(id) {
      await guard();
      const p = must(id);
      p.status = "running";
      p.needs_attention = [];
      return job(id, "run", "Story approved: finishing the edit");
    },
    async clips(id) {
      await guard();
      const p = must(id);
      if (p.kind !== "source") throw new ApiError(404, "no candidates yet");
      const made = new Map([...projects.values()].filter((x) => x.parent === id).map((x) => [x.id.split("__").pop()!, x]));
      const c = (n: number, title: string, family: ClipCandidate["family"], score: number, status: ClipCandidate["status"], why = ""): ClipCandidate => {
        const cid = `c${String(n).padStart(2, "0")}`;
        const child = made.get(cid);
        return {
          id: cid, rank: n, title, hook_text: `${title}.`, family, score, duration_s: 30 + n * 6, status, why,
          scores: { hook: 4, standalone: 4, payoff: 4, energy: 3, shareability: 4 }, reason: "A complete thought with a clear payoff.",
          standalone_risks: n === 3 ? ["mentions 'the second rule' from earlier"] : [], warnings: [],
          excerpt: "Most people save what is left after spending. Flip it: save first, then spend what is left …",
          project: child ? { id: child.id, status: child.status } : null,
        };
      };
      return {
        source_s: 2460, yield_cap: 9, target_s: [20, 75], score_label: "Editor's estimate",
        score_rule: "(hook×3 + standalone×3 + payoff×2 + shareability×2 + energy×1) / 11; keep ≥ 3.0",
        estimate_per_reel: { low_usd: 0.42, high_usd: 0.61, from_edits: 7 },
        candidates: [
          c(1, "Pay yourself first, every month", "tip", 4.45, "selected"),
          c(2, "The ₹5 lakh mistake I made at 25", "story", 4.18, "selected"),
          c(3, "Why the second rule matters", "hot_take", 3.6, "selected"),
          c(4, "Pay yourself first (again)", "tip", 3.9, "rejected", "62% of its words are in a better-ranked pick"),
          c(5, "Small talk about the weather", "story", 2.1, "rejected", "score 2.1 < 3.0"),
        ],
      };
    },
    async makeClips(id, ids, run = true) {
      await guard();
      const src = must(id);
      const jobs: Job[] = [];
      for (const cid of ids) {
        const pid = `${id}__${cid}`;
        if (!projects.has(pid)) {
          const child: Project = { ...clone(src), id: pid, name: `Reel ${cid}`, kind: "clip", parent: id, status: run ? "queued" : "draft",
                                   needs_attention: [], stages: STAGES.map((name) => ({ name, status: "pending", started: null, finished: null, meta: {} })) };
          projects.set(pid, child);
        }
        if (run) jobs.push(makeJob(pid, "run", "Edit", "queued"));
      }
      src.needs_attention = src.needs_attention.filter((a) => a !== "pick the reels to make");
      return { made: ids.map((cid) => `${id}__${cid}`), jobs };
    },
    async libraries() {
      await guard();
      return clone(LIBRARIES);
    },
    async indexLibrary(_kind, folder) {
      await guard();
      if (!folder.trim()) throw new ApiError(400, "Pick a folder to index.");
      return job("_library", "library", `Index ${_kind}`);
    },
    async brands() {
      await guard();
      return clone(brands);
    },
    async saveBrand(id, brand, isNew) {
      await guard();
      if (!brand.client.trim()) throw new ApiError(400, "Client name is required.");
      const i = brands.findIndex((b) => b.id === id);
      if (isNew && i !== -1) throw new ApiError(409, `A brand kit “${id}” already exists.`);
      if (i === -1) brands.push({ id, brand: clone(brand) });
      else brands[i] = { id, brand: clone(brand) };
    },
    async lab() {
      await guard();
      return clone(LAB);
    },
    async labAction(action, body) {
      await guard();
      if (action === "eval" && body?.release && LAB.release_locked) throw new ApiError(409, LAB.lock_reason ?? "Release check is locked.", { error: LAB.lock_reason, detail: { release_locked: true } });
      return job("_lab", action, action);
    },
    async votePairwise(run, reel) {
      await guard();
      const p = LAB.pairwise;
      if (!p || !p.pending.some((x) => x.run === run && x.reel === reel)) throw new ApiError(404, "no such pairwise item");
      p.pending = p.pending.filter((x) => !(x.run === run && x.reel === reel));
      p.agreement = { n: p.agreement.n + 1, agree: p.agreement.agree + 1, rate: (p.agreement.agree + 1) / (p.agreement.n + 1) };
    },
    pairwiseMediaUrl: () => "",
    async listening(set) {
      await guard();
      const list = listenPairs.get(set) ?? [];
      return { set, prompts: 4, pairs: clone(list), summary: list.length ? { votes: list.filter((p) => p.done).length, pairs: list.length,
        rule: "adopt when usable ≥ 70% and it beats the fallback in more than 50% of comparisons", models: {}, generators: {} } : null };
    },
    async prepareListening(set) {
      await guard();
      listenPairs.set(set, [1, 2, 3].map((n) => ({ id: `p${n}`, prompt: `prompt ${n}`, A: `${set}/p${n}/a.wav`, B: `${set}/p${n}/b.wav`, done: false })));
      return job("_lab", "listen", `Listening test: render ${set}`);
    },
    async voteListening(set, vote) {
      await guard();
      const p = (listenPairs.get(set) ?? []).find((x) => x.id === vote.pair);
      if (!p) throw new ApiError(400, `unknown pair ${vote.pair}`);
      p.done = true;
    },
    listeningMediaUrl: () => "",
    async cutCheck() {
      await guard();
      const snippets = cutSnippets.map((s) => ({ ...s, answer: cutVotes.get(s.id) ?? null }));
      return { ready: true, created: 1795000000, snippets, answered: snippets.filter((s) => s.answer).length, total: snippets.length };
    },
    async voteCutCheck(id, answer) {
      await guard();
      if (!cutSnippets.some((s) => s.id === id)) throw new ApiError(400, `no snippet ${id} in the cut check`);
      cutVotes.set(id, answer);
    },
    cutCheckMediaUrl: () => "",
    async setGateMode(gate, mode) {
      await guard();
      const g = LAB.calibration?.gates.find((x) => x.name === gate);
      if (!g) throw new ApiError(404, `no gate ${gate}`);
      if (mode === "block" && g.mode !== "block" && !g.promote_to_block) throw new ApiError(409, `calibration hasn't cleared ${gate} to block yet`);
      g.mode = mode;
      return { gate, mode, recomputed: projects.size };
    },
    async costs() {
      await guard();
      return clone(COSTS);
    },
    async spend() {
      await guard();
      const cap = settings.monthly_cap_usd || 0;
      const month = { claude_usd: COSTS.total_usd, paid_usd: 0, total_usd: COSTS.total_usd };
      return { month, cap_usd: cap || null, estimate: { low_usd: 0.6, high_usd: 0.9, from_edits: 4 }, over_cap: !!cap && month.total_usd + 0.6 >= cap, pending: [] };
    },
    async approveSpend() {
      await guard();
      return {};
    },
    async performance() {
      await guard();
      return { post_url: null, platform: null, readings: [], hold_rate: null, length_s: 32 };
    },
    async addPerformance(_id, reading) {
      await guard();
      const r = { at: Date.now() / 1000, source: "manual" as const, ...reading };
      return { post_url: reading.post_url ?? null, platform: (reading.platform as "instagram") ?? null, readings: [r], hold_rate: r.avg_watch_s ? r.avg_watch_s / 32 : null, length_s: 32 };
    },
    async settings() {
      await guard();
      return clone(settings);
    },
    async saveSettings(s) {
      await guard();
      if (s.max_jobs < 1 || s.max_jobs > 3) throw new ApiError(400, "Edits at once must be between 1 and 3 (memory guard).");
      if (s.projects_dir !== settings.projects_dir) throw new ApiError(400, "the projects folder is set when the studio starts: `reel studio --projects <folder>`");
      const { pexels_key, pixabay_key, ...rest } = s;
      settings = { ...clone(rest), pexels_key_set: settings.pexels_key_set || !!pexels_key?.trim(), pixabay_key_set: settings.pixabay_key_set || !!pixabay_key?.trim() };
      startQueued();
      return clone(settings);
    },
    mediaUrl: () => "",
    libraryMediaUrl: () => "",
    packageZipUrl: () => "",
    subscribe(id, onEvent) {
      const set = subs.get(id) ?? new Set();
      set.add(onEvent);
      subs.set(id, set);
      ensureTicker();
      const p = projects.get(id);
      if (p) setTimeout(() => onEvent(clone({ type: "snapshot", data: p })), 30);
      return () => {
        set.delete(onEvent);
        ensureTicker();
      };
    },
  };
}
