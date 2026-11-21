import { describe, expect, it } from "vitest";
import type { ProjectSummary } from "../api/types";
import { validateAdjust } from "./adjust";
import { EMPTY_FORM, formErrors, templateToForm, toBrief } from "./brief";
import { parseNotes } from "./notes";
import { screenFiles } from "./pendingFiles";
import { badgeOf, sortByAttention } from "./status";
import { beatLabel } from "./format";
import { changes } from "../hooks/notify";

const P = (id: string, status: ProjectSummary["status"], extra: Partial<ProjectSummary> = {}): ProjectSummary => ({
  id,
  name: id,
  created: "2026-11-01T00:00:00Z",
  updated: "2026-11-10T00:00:00Z",
  status,
  stage: null,
  progress: 0,
  duration_s: null,
  cost_usd: 0,
  verdict: null,
  needs_attention: [],
  thumb: null,
  client: null,
  delivered_at: null,
  ...extra,
});

describe("sortByAttention (FR-1, AC-1)", () => {
  it("orders Hold, Failed, Sendable, Editing, Queued, Delivered", () => {
    const list = [
      P("delivered", "sendable", { delivered_at: "2026-11-09T00:00:00Z" }),
      P("editing", "running", { stage: "story" }),
      P("queued", "queued"),
      P("sendable", "sendable"),
      P("failed", "failed"),
      P("hold", "hold"),
    ];
    expect(sortByAttention(list).map((p) => p.id)).toEqual(["hold", "failed", "sendable", "editing", "queued", "delivered"]);
    expect(list[0].id).toBe("delivered"); // input untouched
  });

  it("puts the most recently updated first within a group", () => {
    const a = P("old", "hold", { updated: "2026-11-01T00:00:00Z" });
    const b = P("new", "hold", { updated: "2026-11-12T00:00:00Z" });
    expect(sortByAttention([a, b]).map((p) => p.id)).toEqual(["new", "old"]);
  });

  it("maps statuses to badges", () => {
    expect(badgeOf(P("x", "running"))).toBe("editing");
    expect(badgeOf(P("x", "sendable", { delivered_at: "2026-11-01T00:00:00Z" }))).toBe("delivered");
    expect(badgeOf(P("x", "running", { delivered_at: "2026-11-01T00:00:00Z" }))).toBe("editing"); // re-editing a delivered reel
  });

  it("reads the first timecode of a Reviewer range", async () => {
    const { tcToSeconds } = await import("./format");
    expect(tcToSeconds("0:03.2, 0:38.2, 0:43.2–0:44.2 vs 0:08.2")).toBeCloseTo(3.2);
    expect(tcToSeconds("00:00:12.40")).toBeCloseTo(12.4);
    expect(tcToSeconds("")).toBe(0);
  });
});

describe("parseNotes (FR-7, AC-11)", () => {
  it("parses timed and whole-reel notes and lists unreadable lines", () => {
    const r = parseNotes("0:01 faster\ngibberish line ??\nlove it\n[0:04] cut this\n12s: bigger captions\n- 1:02.5 swap this line");
    expect(r.notes.map((n) => [n.t, n.text])).toEqual([
      [1, "faster"],
      [null, "love it"],
      [4, "cut this"],
      [12, "bigger captions"],
      [62.5, "swap this line"],
    ]);
    expect(r.unreadable).toEqual(["gibberish line ??"]);
  });
});

describe("validateAdjust (FR-8)", () => {
  const ctx = { families: ["bold_pop", "editorial_kinetic"], tracks: ["acoustic_morning"] };
  it("accepts valid values", () => {
    expect(validateAdjust("max_pause_ms", 400, ctx)).toEqual([]);
    expect(validateAdjust("max_pause_ms", 0, ctx)).toEqual([]);
    expect(validateAdjust("look_strength", "0.45", ctx)).toEqual([]);
    expect(validateAdjust("music_track", "none", ctx)).toEqual([]);
    expect(validateAdjust("caption_token", { key: "emph_color", value: "#FF5FA2" }, ctx)).toEqual([]);
  });
  it("explains invalid values in plain words", () => {
    expect(validateAdjust("max_pause_ms", 100, ctx)[0].message).toMatch(/between 300 and 3000/);
    expect(validateAdjust("grain", 0.9, ctx)[0].message).toMatch(/Grain must be between 0 and 0.6/);
    expect(validateAdjust("caption_family", "comic_sans", ctx)[0].code).toBe("unknown_family");
    expect(validateAdjust("caption_token", { key: "emph_color", value: "pink" }, ctx)[0].code).toBe("bad_color");
  });
});

describe("brief form → engine Brief", () => {
  it("sends only Brief keys, the chosen language, deliverables as ids", () => {
    const b = toBrief({ ...EMPTY_FORM, name: "Glow", language: "hinglish", genre: "genre.testimonial", mustKeep: "line one\n\nline two", vocabulary: "DearMa, niacinamide", square: true });
    expect(b).toMatchObject({ project: "Glow", language: "hinglish", genre_hint: "genre.testimonial", must_keep_lines: ["line one", "line two"], vocabulary: ["DearMa", "niacinamide"], deliverables: ["square"], target_length_s: [15, 60] });
    expect(Object.keys(b)).not.toContain("genre");
    expect(formErrors({ ...EMPTY_FORM })).toHaveProperty("name");
    expect(formErrors({ ...EMPTY_FORM, name: "x", minLen: "60", maxLen: "30" })).toHaveProperty("maxLen");
  });

  it("sends the extra inputs block only when something is given", () => {
    expect(toBrief({ ...EMPTY_FORM, name: "x", language: "en" })).not.toHaveProperty("inputs");
    const b = toBrief({ ...EMPTY_FORM, name: "x", language: "en", productScreens: " /a/screens \n\nhttps://x.test/demo.mp4", cameraAngles: "/v/A\n/v/B", cameraOriginals: "no", inputNotes: " B starts late " });
    expect(b.inputs).toEqual({ product_screens: ["/a/screens", "https://x.test/demo.mp4"], camera_angles: ["/v/A", "/v/B"], camera_originals: false, notes: "B starts late" });
    expect(toBrief({ ...EMPTY_FORM, name: "x", language: "en", cameraOriginals: "yes" }).inputs).toEqual({ product_screens: [], camera_angles: [], camera_originals: true, notes: null });
  });

  it("requires the spoken language (never auto-detected); an old 'auto' template must choose again", () => {
    expect(EMPTY_FORM.language).toBe("");
    expect(formErrors({ ...EMPTY_FORM, name: "x" })).toHaveProperty("language");
    expect(formErrors({ ...EMPTY_FORM, name: "x", language: "hi" })).not.toHaveProperty("language");
    expect(templateToForm({ language: "auto", tone: "warm" })).toMatchObject({ language: "", tone: "warm" });
    expect(templateToForm({ language: "en" }).language).toBe("en");
  });
});

describe("beat names (A3) and notifications (E2)", () => {
  it("shows the Editor's beat ids as words", () => {
    expect(beatLabel("cta")).toBe("Call to action");
    expect(beatLabel("beat.proof")).toBe("Proof");
    expect(beatLabel("setup ")).toBe("Setup");
    expect(beatLabel("set_up_the_problem")).toBe("Set up the problem");
    expect(beatLabel(null)).toBe("Line");
  });

  it("notifies only on a change into a status that needs the owner", () => {
    const prev = new Map<string, ProjectSummary["status"]>([["a", "running"], ["b", "running"], ["c", "hold"]]);
    const now = [P("a", "sendable"), P("b", "running"), P("c", "hold"), P("d", "failed")];
    expect(changes(prev, now).map((x) => [x.p.id, x.text])).toEqual([["a", "is Sendable"]]); // d is new: no history, no alert
    expect(changes(new Map([["s", "running"]]), [P("s", "source")])[0].text).toMatch(/reels ready/);
  });

  it("a long recording waiting for picks needs the owner", () => {
    expect(badgeOf(P("s", "source"))).toBe("source");
  });
});

describe("screenFiles (FR-2, AC-3)", () => {
  it("rejects non-video files with a message naming them", () => {
    const r = screenFiles([new File(["x"], "clip.MP4"), new File(["x"], "brief.pdf")]);
    expect(r.ok.map((f) => f.name)).toEqual(["clip.MP4"]);
    expect(r.rejected[0].reason).toContain("brief.pdf");
  });
});
