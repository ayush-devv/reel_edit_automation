// Brief form ⇄ engine Brief (engine/src/reel/brief.py, extra="forbid": only these keys may be sent).
import type { Brief, BriefInputs, UseCategory } from "../api/types";

export const PLATFORMS = [
  { id: "platform.instagram_reels", label: "Instagram Reels" },
  { id: "platform.youtube_shorts", label: "YouTube Shorts" },
  { id: "platform.tiktok", label: "TikTok" },
];
export const GOALS = [
  "goal.watch_through",
  "goal.retention_first_3s",
  "goal.cta_conversion",
  "goal.trust",
  "goal.shares_saves",
  "goal.brand_recall",
  "goal.emotion",
  "goal.energy",
  "goal.clarity",
  "goal.rewatch",
];
export const GENRES = [
  "genre.talking_head",
  "genre.podcast_clip",
  "genre.interview",
  "genre.testimonial",
  "genre.tutorial",
  "genre.product",
  "genre.brand_story",
  "genre.vlog",
  "genre.montage",
  "genre.event_recap",
  "genre.transformation",
];

export interface BriefForm {
  name: string;
  client: string;
  /** Required: the spoken language is never auto-detected ("" = not chosen yet). */
  language: "" | "en" | "hi" | "hinglish";
  platform: string;
  goal: string;
  audience: string;
  genre: string;
  minLen: string;
  maxLen: string;
  script: "latin" | "devanagari" | "mixed";
  mustKeep: string;
  cta: string;
  products: string;
  banned: string;
  tone: string;
  vocabulary: string;
  notes: string;
  feed45: boolean;
  square: boolean;
  /** Usage rights (licence gate): a political client can't use Pixabay assets, etc. */
  useCategories: UseCategory[];
  purpose: "editorial" | "organic" | "promo" | "paid_ad";
  acceptCredits: boolean;
  /** 3c.1: gentle skin smoothing on the speaker (opt-in; never for minors). */
  beauty: boolean;
  /** Extra inputs (brief `inputs`): one path or URL per line. */
  productScreens: string;
  cameraAngles: string;
  /** "" = not said. */
  cameraOriginals: "" | "yes" | "no";
  inputNotes: string;
}

export const EMPTY_FORM: BriefForm = {
  name: "",
  client: "",
  language: "",
  platform: "platform.instagram_reels",
  goal: "",
  audience: "",
  genre: "",
  minLen: "15",
  maxLen: "60",
  script: "latin",
  mustKeep: "",
  cta: "",
  products: "",
  banned: "",
  tone: "",
  vocabulary: "",
  notes: "",
  feed45: false,
  square: false,
  useCategories: [],
  purpose: "promo",
  acceptCredits: true,
  beauty: false,
  productScreens: "",
  cameraAngles: "",
  cameraOriginals: "",
  inputNotes: "",
};

/** The owner's defaults (Settings → default brief and deliverables, FR-12) applied to an empty form. */
export function formWithDefaults(d: Partial<Brief>, deliverables: string[]): BriefForm {
  const f: BriefForm = { ...EMPTY_FORM };
  if (d.platform) f.platform = d.platform;
  if (d.language === "en" || d.language === "hi" || d.language === "hinglish") f.language = d.language;
  if (d.caption_script) f.script = d.caption_script;
  if (d.goal) f.goal = d.goal;
  if (d.genre_hint) f.genre = d.genre_hint;
  if (d.target_length_s) [f.minLen, f.maxLen] = d.target_length_s.map(String);
  if (d.tone) f.tone = d.tone;
  if (d.cta) f.cta = d.cta;
  f.feed45 = deliverables.includes("feed_4x5");
  f.square = deliverables.includes("square");
  return f;
}

const isLanguage = (v: unknown): v is "en" | "hi" | "hinglish" => v === "en" || v === "hi" || v === "hinglish";

const lines = (s: string) => s.split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
const csv = (s: string) => s.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);
const opt = (s: string) => (s.trim() ? s.trim() : null);

export function formErrors(f: BriefForm): Partial<Record<keyof BriefForm, string>> {
  const e: Partial<Record<keyof BriefForm, string>> = {};
  if (!f.name.trim()) e.name = "Give the project a name.";
  if (!isLanguage(f.language)) e.language = "Choose the language spoken in the footage (it is never detected).";
  const a = Number(f.minLen);
  const b = Number(f.maxLen);
  if (!Number.isFinite(a) || !Number.isFinite(b) || a <= 0 || b <= 0) e.maxLen = "Enter the length range in seconds.";
  else if (a >= b) e.maxLen = "The minimum must be shorter than the maximum.";
  else if (b > 180) e.maxLen = "Reels are at most 180 s.";
  return e;
}

export function toBrief(f: BriefForm): Brief {
  const brief: Brief = {
    project: f.name.trim(),
    client: opt(f.client),
    platform: f.platform,
    goal: opt(f.goal),
    audience: opt(f.audience),
    genre_hint: opt(f.genre),
    target_length_s: [Number(f.minLen), Number(f.maxLen)],
    language: f.language || null,
    caption_script: f.script,
    must_keep_lines: lines(f.mustKeep),
    cta: opt(f.cta),
    product_names: csv(f.products),
    banned_claims: lines(f.banned),
    tone: opt(f.tone),
    vocabulary: csv(f.vocabulary),
    notes: opt(f.notes),
    deliverables: [...(f.feed45 ? (["feed_4x5"] as const) : []), ...(f.square ? (["square"] as const) : [])],
    use_categories: f.useCategories,
    purpose: f.purpose,
    accept_credits: f.acceptCredits,
    ...(f.beauty ? { beauty: true } : {}),
  };
  const inputs = toInputs(f);
  if (inputs) brief.inputs = inputs;
  return brief;
}

/** The brief's optional `inputs` block, or null when nothing was given (older briefs stay as they were). */
export function toInputs(f: BriefForm): BriefInputs | null {
  const inputs: BriefInputs = {
    product_screens: lines(f.productScreens),
    camera_angles: lines(f.cameraAngles),
    camera_originals: f.cameraOriginals === "" ? null : f.cameraOriginals === "yes",
    notes: opt(f.inputNotes),
  };
  const given = inputs.product_screens!.length || inputs.camera_angles!.length || inputs.camera_originals !== null || inputs.notes;
  return given ? inputs : null;
}

/** A saved template (server-side) back into a form: unknown keys dropped, missing keys from EMPTY_FORM. */
export function templateToForm(t: Record<string, unknown>): BriefForm {
  const f: BriefForm = { ...EMPTY_FORM };
  for (const k of Object.keys(EMPTY_FORM) as (keyof BriefForm)[]) {
    if (k in t && typeof t[k] === typeof EMPTY_FORM[k]) (f as unknown as Record<string, unknown>)[k] = t[k];
  }
  if (!isLanguage(f.language)) f.language = ""; // a template saved with the old "auto" must choose again
  if (!["", "yes", "no"].includes(f.cameraOriginals)) f.cameraOriginals = "";
  return { ...f, name: "" };
}

const TEMPLATES_KEY = "reel.briefTemplates";

/** Templates this browser saved before they moved to the engine (read once, migrated, then cleared). */
export function legacyTemplates(): Record<string, Record<string, unknown>> {
  try {
    return JSON.parse(localStorage.getItem(TEMPLATES_KEY) ?? "{}") as Record<string, Record<string, unknown>>;
  } catch {
    return {};
  }
}

export function clearLegacyTemplates(): void {
  try {
    localStorage.removeItem(TEMPLATES_KEY);
  } catch {
    /* storage unavailable */
  }
}
