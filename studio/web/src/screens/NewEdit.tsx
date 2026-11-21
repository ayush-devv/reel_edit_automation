// FR-2 Start a new edit: drop videos, fill the brief, pick a brand, start (or queue) the run.
import { useEffect, useId, useRef, useState, type DragEvent, type ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useApi } from "../api/context";
import { friendlyError } from "../api/errors";
import { Icon } from "../components/icons";
import { PageHeader } from "../components/Shell";
import { Button, cx, Field, Notice, Panel, ProgressBar, Segmented, Select, TextArea, TextInput, Toggle } from "../components/ui";
import { useStatus } from "../hooks/status";
import { useQuery } from "../hooks/useQuery";
import { USE_CATEGORIES } from "../api/types";
import { clearLegacyTemplates, EMPTY_FORM, formErrors, formWithDefaults, GENRES, GOALS, legacyTemplates, PLATFORMS, templateToForm, toBrief, type BriefForm } from "../lib/brief";
import { bytes, prettyId } from "../lib/format";
import { screenFiles, takePendingFiles } from "../lib/pendingFiles";

function useFieldId() {
  return useId();
}

function TF({ label, value, onChange, hint, placeholder, error, required }: { label: string; value: string; onChange: (v: string) => void; hint?: ReactNode; placeholder?: string; error?: string; required?: boolean }) {
  const id = useFieldId();
  return (
    <Field label={label + (required ? " *" : "")} htmlFor={id} hint={hint} error={error}>
      <TextInput id={id} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} aria-required={required} aria-invalid={!!error} />
    </Field>
  );
}

/** 3a.2: what this client's approved reels looked like, and "match a past reel". */
function ClientStyleCard({ client, match, onMatch }: { client: string; match: string; onMatch: (id: string) => void }) {
  const api = useApi();
  const [name, setName] = useState(client.trim());
  useEffect(() => {
    const t = setTimeout(() => setName(client.trim()), 400);
    return () => clearTimeout(t);
  }, [client]);
  const q = useQuery(() => (name ? api.clientStyle(name) : Promise.resolve(null)), [api, name]);
  const s = q.data;
  if (!s || (!s.profile && !s.reels.length && !s.performance?.reels)) return null;
  const p = s.profile;
  return (
    <div className="col-span-2 rounded-control border border-line-subtle bg-bg-raised p-3" aria-label="This client's style">
      {p && (
        <p className="text-meta text-fg-secondary">
          <span className="text-fg-primary">{s.client}’s style</span> from {p.reels} approved reel{p.reels === 1 ? "" : "s"}: captions{" "}
          {prettyId(p.caption_family ?? "—")} · look {p.look ?? "—"} · about {p.cuts_per_min ?? "—"} cuts/min · {p.length_s ? `${Math.round(p.length_s)} s` : "—"}
          {p.recurring_settings.length > 0 && <> · always: {p.recurring_settings.map((r) => `${r.kind.replace(/_/g, " ")} ${String(r.value)}`).join(", ")}</>}.
          The Editor follows it unless the brief says otherwise.
        </p>
      )}
      {s.performance && s.performance.reels > 0 && (
        <div className="mt-2 text-meta text-fg-secondary" aria-label="How their reels did">
          {s.performance.what_worked.length > 0 ? (
            <>
              <span className="text-fg-primary">What worked: </span>
              {s.performance.what_worked.join("; ")}.
            </>
          ) : (
            <>Posting numbers for {s.performance.reels} reel{s.performance.reels === 1 ? "" : "s"}; {s.performance.needs > 0 ? `${s.performance.needs} more with watch time to see what worked` : "no clear pattern yet"}.</>
          )}{" "}
          <span className="text-fg-muted">{s.performance.caveat}</span>
        </div>
      )}
      {s.reels.some((r) => r.has_video) && (
        <label className="mt-2 flex items-center gap-2 text-meta text-fg-secondary">
          Edit like
          <Select aria-label="Match a past reel" value={match} onChange={(e) => onMatch(e.target.value)} className="h-8 w-64">
            <option value="">their usual style</option>
            {s.reels.filter((r) => r.has_video).map((r) => (
              <option key={r.id} value={r.id}>{r.name}</option>
            ))}
          </Select>
        </label>
      )}
    </div>
  );
}

function TA({ label, value, onChange, hint, placeholder, rows = 3 }: { label: string; value: string; onChange: (v: string) => void; hint?: ReactNode; placeholder?: string; rows?: number }) {
  const id = useFieldId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <TextArea id={id} value={value} placeholder={placeholder} rows={rows} onChange={(e) => onChange(e.target.value)} />
    </Field>
  );
}

function SF({ label, value, onChange, children, hint }: { label: string; value: string; onChange: (v: string) => void; children: ReactNode; hint?: ReactNode }) {
  const id = useFieldId();
  return (
    <Field label={label} htmlFor={id} hint={hint}>
      <Select id={id} value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </Select>
    </Field>
  );
}

export default function NewEdit() {
  const api = useApi();
  const nav = useNavigate();
  const { health, jobs } = useStatus();
  const brands = useQuery(() => api.brands(), [api]);
  const settings = useQuery(() => api.settings(), [api]);
  const spend = useQuery(() => api.spend(), [api]);
  const [files, setFiles] = useState<File[]>([]);
  const [rejected, setRejected] = useState<{ name: string; reason: string }[]>([]);
  const [form, setForm] = useState<BriefForm>(EMPTY_FORM);
  const [brand, setBrand] = useState("");
  const [refUrl, setRefUrl] = useState("");
  const keySet = !!(settings.data?.pexels_key_set || settings.data?.pixabay_key_set);
  const [stockWanted, setStockWanted] = useState(true);
  const stock = keySet && stockWanted;
  const [sent, setSent] = useState<{ loaded: number; total: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [touched, setTouched] = useState(false);
  const [templates, setTemplates] = useState<Record<string, Record<string, unknown>>>({});
  const [brollFolder, setBrollFolder] = useState("");
  const [previewFirst, setPreviewFirst] = useState(false);
  const [longRecording, setLongRecording] = useState(false);
  const [storyCheckin, setStoryCheckin] = useState(false);
  const [matchProject, setMatchProject] = useState("");
  const [sourcePath, setSourcePath] = useState("");
  const [dragOver, setDragOver] = useState(false);

  // Brief templates live in the engine (~/.config/reel/templates.json); a browser's old copy is moved there once.
  useEffect(() => {
    let live = true;
    (async () => {
      try {
        let all = await api.templates();
        const old = legacyTemplates();
        if (Object.keys(old).length) {
          all = await api.saveTemplates({ ...old, ...all });
          clearLegacyTemplates();
        }
        if (live) setTemplates(all);
      } catch {
        /* templates are optional */
      }
    })();
    return () => {
      live = false;
    };
  }, [api]);
  const fileInput = useRef<HTMLInputElement>(null);

  const addFiles = (list: File[]) => {
    const { ok, rejected: bad } = screenFiles(list);
    setFiles((f) => [...f, ...ok.filter((n) => !f.some((x) => x.name === n.name && x.size === n.size))]);
    setRejected(bad);
    if (ok.length && !form.name) set("name", ok[0].name.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " "));
  };

  // Settings → default brief / deliverables fill the empty form once (the name the files suggested is kept).
  const defaultsApplied = useRef(false);
  useEffect(() => {
    if (!settings.data || defaultsApplied.current) return;
    defaultsApplied.current = true;
    const d = formWithDefaults(settings.data.default_brief, settings.data.default_deliverables);
    setForm((f) => ({ ...d, name: f.name }));
  }, [settings.data]);

  useEffect(() => {
    const pending = takePendingFiles();
    if (pending.length) addFiles(pending);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  function set<K extends keyof BriefForm>(k: K, v: BriefForm[K]) {
    setForm((f) => ({ ...f, [k]: v }));
  }

  const errors = formErrors(form);
  const running = jobs?.running.length ?? health?.jobs.running ?? 0;
  const limit = health?.jobs.limit ?? 3;
  const willQueue = running >= limit;

  // Per-file progress from the cumulative bytes of the multipart body (files are sent in order).
  const perFile = (i: number): number | null => {
    if (!sent) return null;
    const scale = sent.total / Math.max(1, files.reduce((a, f) => a + f.size, 0));
    const before = files.slice(0, i).reduce((a, f) => a + f.size, 0) * scale;
    return Math.max(0, Math.min(1, (sent.loaded - before) / Math.max(1, files[i].size * scale)));
  };

  async function start() {
    setTouched(true);
    setError(null);
    if (Object.keys(errors).length) return;
    const localFile = files.length ? "" : sourcePath.trim();
    if (!files.length && !localFile) {
      setError("Add at least one video file, or name a file on this Mac.");
      return;
    }
    // 4.1: past the monthly cap, ask before uploading (never after: a big upload must not be sent twice)
    let spendAnyway = false;
    try {
      const st = await api.spend();
      if (st.over_cap) {
        if (!window.confirm(`This month's AI spend ($${st.month.total_usd.toFixed(2)}) has reached your $${(st.cap_usd ?? 0).toFixed(2)} cap. Start this edit anyway?`)) return;
        spendAnyway = true;
      }
    } catch {
      /* the server checks again */
    }
    setBusy(true);
    try {
      const input = { spend_anyway: spendAnyway, files, name: form.name.trim(), brief: toBrief(form), brand: brand || null, reference_url: refUrl.trim() || null, stock, broll_folder: brollFolder.trim() || null,
                      preview_first: previewFirst && !longRecording, mode: longRecording ? ("long" as const) : ("reel" as const),
                      story_checkin: storyCheckin && !longRecording, match_project: matchProject || null, source_path: localFile || null };
      const { id } = await api.createProject(input, (loaded, total) =>
        setSent({ loaded, total }),
      );
      nav(`/p/${id}/live`);
    } catch (e) {
      setError(friendlyError(e));
      setBusy(false);
    }
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    addFiles([...e.dataTransfer.files]);
  };

  return (
    <div className="w-full px-8 py-8">
      <PageHeader
        title="New edit"
        subtitle="Add the raw footage and the client’s brief. Only the project name and the spoken language are required."
        actions={
          Object.keys(templates).length > 0 ? (
            <div className="w-56">
              <Select
                aria-label="Use a saved brief template"
                value=""
                onChange={(e) => {
                  const t = templates[e.target.value];
                  if (t) setForm((f) => ({ ...templateToForm(t), name: f.name }));
                }}
              >
                <option value="">Use a brief template…</option>
                {Object.keys(templates).map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </Select>
            </div>
          ) : null
        }
      />

      <div className="grid grid-cols-12 gap-x-10 gap-y-2">
        <div className="col-span-12 xl:col-span-5">
          <Panel title="Footage">
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragOver(true);
              }}
              onDragLeave={() => setDragOver(false)}
              onDrop={onDrop}
              className={cx(
                "flex flex-col items-center justify-center gap-2 rounded-surface border border-dashed px-6 py-12 text-center transition-colors duration-hover",
                dragOver ? "border-signal bg-bg-overlay" : "border-line-control bg-bg-raised",
              )}
            >
              <Icon name="upload" size={24} className="text-fg-secondary" />
              <p className="text-section">Drop video files here</p>
              <p className="text-meta text-fg-muted">mp4, mov, m4v, mkv or webm · up to 4 GB each</p>
              <Button className="mt-2" icon="folder" onClick={() => fileInput.current?.click()}>
                Choose files
              </Button>
              <input
                ref={fileInput}
                type="file"
                multiple
                accept=".mp4,.mov,.m4v,.mkv,.webm,video/*"
                className="sr-only"
                tabIndex={-1}
                aria-label="Choose video files"
                onChange={(e) => {
                  addFiles([...(e.target.files ?? [])]);
                  e.target.value = "";
                }}
              />
            </div>
            {rejected.length > 0 && (
              <div className="mt-4 space-y-2">
                {rejected.map((r) => (
                  <Notice key={r.name} tone="error" title="Not added">
                    {r.reason}
                  </Notice>
                ))}
              </div>
            )}
            <div className="mt-4">
              <label htmlFor="source-path" className="mb-1.5 block text-meta text-fg-secondary">
                Or use a file on this Mac (long recordings, any size)
              </label>
              <TextInput
                id="source-path"
                value={sourcePath}
                disabled={files.length > 0}
                onChange={(e) => {
                  setSourcePath(e.target.value);
                  const base = e.target.value.trim().split("/").pop() ?? "";
                  if (base && !form.name) set("name", base.replace(/\.[^.]+$/, "").replace(/[_-]+/g, " "));
                }}
                placeholder="/Users/you/Movies/podcast-ep12.mp4"
                className="font-mono text-mono"
              />
              <p className="mt-1 text-meta text-fg-muted">Used where it is, with no upload or copy. Keep the file there until the edit is done.</p>
            </div>
            {files.length > 0 && (
              <ul className="mt-4 divide-y divide-line-subtle border-b border-line-subtle" aria-label="Files to upload">
                {files.map((f, i) => (
                  <li key={f.name + f.size} className="py-3">
                    <div className="mb-2 flex items-center justify-between gap-3">
                      <span className="flex min-w-0 items-center gap-2">
                        <Icon name="film" size={16} className="shrink-0 text-fg-muted" />
                        <span className="truncate">{f.name}</span>
                      </span>
                      <span className="flex shrink-0 items-center gap-2">
                        <span className="font-mono text-mono text-fg-muted">{bytes(f.size)}</span>
                        {!busy && (
                          <button type="button" className="text-fg-muted hover:text-fg-primary" aria-label={`Remove ${f.name}`} onClick={() => setFiles((x) => x.filter((_, j) => j !== i))}>
                            <Icon name="x" size={16} />
                          </button>
                        )}
                      </span>
                    </div>
                    <ProgressBar value={perFile(i) ?? 0} label={`Upload ${f.name}`} tone={perFile(i) === 1 ? "ok" : "ai"} />
                  </li>
                ))}
              </ul>
            )}
          </Panel>

          <Panel title="Extras">
            <div className="space-y-4">
              <SF
                label="Brand kit"
                value={brand}
                onChange={(v) => {
                  setBrand(v);
                  setStoryCheckin(!!(brands.data ?? []).find((b) => b.id === v)?.brand.story_checkin); // the client's default; still changeable
                }}
                hint="Locks the brand’s colours, caption style and look."
              >
                <option value="">No brand kit</option>
                {(brands.data ?? []).map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.brand.client}
                  </option>
                ))}
              </SF>
              <Toggle
                checked={stock}
                disabled={!keySet}
                onChange={setStockWanted}
                label="Find stock b-roll for this talk"
                description={
                  keySet
                    ? "The Editor writes searches from what is said and picks cutaways from Pixabay / Pexels (free for commercial use). Clips stay in this project."
                    : "Needs a free Pixabay API key (pixabay.com/api/docs). Add it in Settings."
                }
              />
              <Toggle
                checked={longRecording}
                onChange={setLongRecording}
                label="Long recording → several reels"
                description="For a podcast, webinar or talk: it is analysed once, then the Clip Miner proposes standalone reels. You pick which ones to make; each becomes its own project."
              />
              <Toggle
                checked={storyCheckin && !longRecording}
                disabled={longRecording}
                onChange={setStoryCheckin}
                label="Check the story before the full edit"
                description="Stops after the Editor picks the hook and lines: you see them in plain words, tick suggestions or write a change, then the full edit runs. Saves a render on a story you'd reject."
              />
              <Toggle
                checked={previewFirst && !longRecording}
                disabled={longRecording}
                onChange={setPreviewFirst}
                label="Show two looks of the hook first"
                description="Renders the opening seconds in the Editor's look and an alternative (caption style + colour). The full reel waits for your pick."
              />
              <TF
                label="Client b-roll folder (optional)"
                value={brollFolder}
                onChange={setBrollFolder}
                placeholder="/Users/you/Clients/acme/broll"
                hint="A folder on this Mac with the client’s own cutaway clips. The Editor describes them and may cut to them."
              />
              <TF label="Reference reel (optional)" value={refUrl} onChange={setRefUrl} placeholder="/Users/you/Downloads/reference.mp4" hint="A video file on this Mac (links aren’t supported). The Editor studies its pacing and caption style." />
            </div>
          </Panel>

          <Panel title="Extra footage (optional)">
            <p className="mb-4 text-meta text-fg-muted">Some styles need more than the talk: product screens for a tutorial, every camera angle for a multicam edit. Recorded with the brief so the Editor knows they exist; they are not cut into this edit yet.</p>
            <div className="space-y-4">
              <TA label="Product screens" value={form.productScreens} onChange={(v) => set("productScreens", v)} rows={2} hint="One file, folder or link per line: screen recordings or screenshots of the product." placeholder="/Users/you/Clients/acme/app-screens" />
              <TA label="Camera angles" value={form.cameraAngles} onChange={(v) => set("cameraAngles", v)} rows={2} hint="One file or folder per line: every angle of the shoot." placeholder={"/Volumes/Card/A-cam\n/Volumes/Card/B-cam"} />
              <Field label="Are these the camera originals?" hint="Not compressed copies (from WhatsApp, Drive previews, screen recordings of the footage).">
                <Segmented
                  label="Are these the camera originals?"
                  value={form.cameraOriginals}
                  onChange={(v) => set("cameraOriginals", v)}
                  options={[
                    { value: "", label: "Not said" },
                    { value: "yes", label: "Yes, originals" },
                    { value: "no", label: "No, copies" },
                  ]}
                />
              </Field>
              <TF label="Notes on the extra footage" value={form.inputNotes} onChange={(v) => set("inputNotes", v)} placeholder="e.g. B-cam starts 2 s late" />
            </div>
          </Panel>
        </div>

        <div className="col-span-12 xl:col-span-7">
          {/* The brief in three groups (Basics · Format · Content), each a hairline section. */}
          <Panel title="Basics">
            <div className="grid grid-cols-2 gap-x-4 gap-y-5">
              <TF label="Project name" required value={form.name} onChange={(v) => set("name", v)} error={touched ? errors.name : undefined} placeholder="e.g. Glow serum testimonial" />
              <TF label="Client" value={form.client} onChange={(v) => set("client", v)} placeholder="e.g. DearMa Skincare" />
              {form.client.trim() && <ClientStyleCard client={form.client} match={matchProject} onMatch={setMatchProject} />}
              <SF label="Goal" value={form.goal} onChange={(v) => set("goal", v)}>
                <option value="">Let the Editor decide</option>
                {GOALS.map((g) => (
                  <option key={g} value={g}>
                    {prettyId(g)}
                  </option>
                ))}
              </SF>
              <TF label="Audience" value={form.audience} onChange={(v) => set("audience", v)} placeholder="e.g. women 22–35 with sensitive skin" />
            </div>
          </Panel>
          <Panel title="Format">
            <div className="grid grid-cols-2 gap-x-4 gap-y-5">
              <Field label="Language *" error={touched ? errors.language : undefined} hint="The language spoken in the footage. It is never detected: a guess can turn Hindi speech into an English translation.">
                <Segmented
                  label="Language"
                  value={form.language}
                  onChange={(v) => set("language", v)}
                  options={[
                    { value: "en", label: "English" },
                    { value: "hi", label: "Hindi" },
                    { value: "hinglish", label: "Hinglish" },
                  ]}
                />
              </Field>
              <Field label="Caption script">
                <Segmented
                  label="Caption script"
                  value={form.script}
                  onChange={(v) => set("script", v)}
                  options={[
                    { value: "latin", label: "Latin" },
                    { value: "devanagari", label: "Devanagari" },
                    { value: "mixed", label: "Mixed" },
                  ]}
                />
              </Field>
              <SF label="Platform" value={form.platform} onChange={(v) => set("platform", v)}>
                {PLATFORMS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.label}
                  </option>
                ))}
              </SF>
              <Field label="Target length (seconds)" error={touched ? errors.maxLen : undefined}>
                <div className="flex items-center gap-2">
                  <TextInput aria-label="Minimum seconds" inputMode="numeric" value={form.minLen} onChange={(e) => set("minLen", e.target.value)} />
                  <span className="text-fg-muted">to</span>
                  <TextInput aria-label="Maximum seconds" inputMode="numeric" value={form.maxLen} onChange={(e) => set("maxLen", e.target.value)} />
                </div>
              </Field>
              <fieldset className="col-span-2">
                <legend className="mb-2 text-meta text-fg-secondary">Extra deliverables (the 9:16 master is always made)</legend>
                <div className="flex gap-6">
                  {(
                    [
                      ["feed45", "4:5 feed"],
                      ["square", "Square 1:1"],
                    ] as const
                  ).map(([k, l]) => (
                    <label key={k} className="flex cursor-pointer items-center gap-2 text-body">
                      <input type="checkbox" className="h-4 w-4 accent-[#F2A93B]" checked={form[k]} onChange={(e) => set(k, e.target.checked)} />
                      {l}
                    </label>
                  ))}
                </div>
              </fieldset>
            </div>
          </Panel>
          <Panel title="Content">
            <div className="grid grid-cols-2 gap-x-4 gap-y-5">
              <SF label="Genre" value={form.genre} onChange={(v) => set("genre", v)}>
                <option value="">Detect from footage</option>
                {GENRES.map((g) => (
                  <option key={g} value={g}>
                    {prettyId(g)}
                  </option>
                ))}
              </SF>
              <TF label="Tone" value={form.tone} onChange={(v) => set("tone", v)} placeholder="e.g. warm, honest" />
              <TF label="Call to action" value={form.cta} onChange={(v) => set("cta", v)} placeholder="e.g. Link in bio" />
              <TF label="Product names" value={form.products} onChange={(v) => set("products", v)} hint="Comma-separated." placeholder="DearMa, Glow Serum" />
              <div className="col-span-2">
                <TA label="Must-keep lines" value={form.mustKeep} onChange={(v) => set("mustKeep", v)} hint="One per line. The validator refuses edits that drop them." placeholder="ten days later my skin felt calm" />
              </div>
              <TA label="Banned claims" value={form.banned} onChange={(v) => set("banned", v)} hint="One per line." placeholder="cures acne" rows={2} />
              <TA label="Spelling vocabulary" value={form.vocabulary} onChange={(v) => set("vocabulary", v)} hint="Names and terms to spell right, comma-separated." placeholder="DearMa, niacinamide" rows={2} />
              <div className="col-span-2">
                <TA label="Notes for the Editor" value={form.notes} onChange={(v) => set("notes", v)} rows={2} />
              </div>
            </div>
          </Panel>
          <Panel title="Usage rights">
            <p className="mb-4 text-meta text-fg-muted">Decides which music, sound effects and stock footage this reel may use. Most clients need nothing here.</p>
            <div className="grid grid-cols-2 gap-x-4 gap-y-5">
              <SF label="What the reel is for" value={form.purpose} onChange={(v) => set("purpose", v as BriefForm["purpose"])}>
                <option value="promo">A brand’s promotion (default)</option>
                <option value="paid_ad">A paid ad</option>
                <option value="organic">The creator’s own post</option>
                <option value="editorial">News / editorial</option>
              </SF>
              <Toggle
                checked={form.acceptCredits}
                onChange={(v) => set("acceptCredits", v)}
                label="The client accepts music credits in the caption"
                description="Off: only music and sounds that need no credit are used (today’s free music library needs one)."
              />
              <Toggle
                checked={form.beauty}
                onChange={(v) => set("beauty", v)}
                label="Beauty pass (light)"
                description="Gently smoother skin on the speaker, measured so it never looks filtered. Off by default. Don’t use it on minors."
              />
              <fieldset className="col-span-2">
                <legend className="mb-2 text-meta text-fg-secondary">The client is in one of these areas (some stock licences forbid them)</legend>
                <div className="flex flex-wrap gap-x-6 gap-y-2">
                  {USE_CATEGORIES.map((c) => (
                    <label key={c} className="flex cursor-pointer items-center gap-2 text-body capitalize">
                      <input
                        type="checkbox"
                        className="h-4 w-4 accent-[#F2A93B]"
                        checked={form.useCategories.includes(c)}
                        onChange={(e) => set("useCategories", e.target.checked ? [...form.useCategories, c] : form.useCategories.filter((x) => x !== c))}
                      />
                      {c}
                    </label>
                  ))}
                </div>
              </fieldset>
            </div>
          </Panel>

          {/* Docked action bar: a hairline above, the app background behind. No blur, no card. */}
          <div className="sticky bottom-0 flex flex-wrap items-center justify-between gap-3 border-t border-line-subtle bg-bg-base py-4">
            <div className="min-w-[260px] flex-1 text-meta text-fg-secondary">
              {willQueue ? (
                <span className="flex items-center gap-2 text-fg-secondary">
                  <Icon name="clock" size={16} /> {running} of {limit} edits running — this one will be queued and starts when a slot frees up.
                </span>
              ) : (
                <span className="flex items-center gap-2">
                  <span className="h-2 w-2 rounded-full bg-st-sendable" aria-hidden="true" /> {running} of {limit} edits running — starts right away.
                </span>
              )}
              {spend.data && (
                <p className={cx("mt-1", spend.data.over_cap ? "text-st-hold" : "text-fg-muted")}>
                  {spend.data.estimate
                    ? `AI cost of this edit ≈ $${spend.data.estimate.low_usd.toFixed(2)}–$${spend.data.estimate.high_usd.toFixed(2)}`
                    : "AI cost: estimated after 3 edits"}
                  {` · this month $${spend.data.month.total_usd.toFixed(2)}`}
                  {spend.data.cap_usd ? ` of $${spend.data.cap_usd.toFixed(2)}` : ""}
                  {spend.data.over_cap ? " · at the cap: it will ask first" : ""}
                </p>
              )}
              {error && (
                <p className="mt-1 text-st-fail" role="alert">
                  {error}
                </p>
              )}
            </div>
            <div className="flex gap-2">
              <Button
                variant="ghost"
                onClick={() => {
                  const n = window.prompt("Save this brief as a template named:", form.client || "My template");
                  if (n) {
                    api.saveTemplates({ ...templates, [n]: { ...form, name: "" } }).then(setTemplates, (e) => setError(friendlyError(e)));
                  }
                }}
              >
                Save as template
              </Button>
              <Button variant="primary" icon="play" busy={busy} onClick={start}>
                {busy ? "Uploading…" : willQueue ? "Queue edit" : "Start edit"}
              </Button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
