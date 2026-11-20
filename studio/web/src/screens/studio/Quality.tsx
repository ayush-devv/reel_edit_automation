// FR-11 Quality lab: gold set (held-out pairs locked, AC-15), score history, calibration, self-improvement.
import { useState } from "react";
import { Link } from "react-router-dom";
import { useApi } from "../../api/context";
import { friendlyError } from "../../api/errors";
import type { CalibrationGate, EvalRun, GoldPair, ImproveEntry, Lab } from "../../api/types";
import { Icon } from "../../components/icons";
import { PageHeader } from "../../components/Shell";
import { Table } from "../../components/Table";
import { Button, cx, Field, Loading, Mono, Notice, Panel, TextInput } from "../../components/ui";
import { useQuery } from "../../hooks/useQuery";
import { color } from "../../theme/tokens";

const pct = (x: number | null | undefined) => (typeof x === "number" ? `${Math.round(x * 100)}%` : "—");
const gateName = (id: string) => (id ? id[0].toUpperCase() + id.slice(1).replace(/_/g, " ") : id);

const OUTCOME: Record<ImproveEntry["outcome"], { icon: "check" | "x" | "clock"; tone: string; text: (h: ImproveEntry) => string }> = {
  accepted: { icon: "check", tone: "text-st-sendable", text: (h) => `Accepted · +${((h.gain ?? 0) * 100).toFixed(1)} points` },
  rejected: { icon: "x", tone: "text-st-fail", text: (h) => `Rejected${h.reason ? ` · ${h.reason}` : ""}` },
  invalid: { icon: "x", tone: "text-st-fail", text: (h) => `Proposal refused by the checks${h.reason ? ` · ${h.reason}` : ""}` },
  dry_run: { icon: "clock", tone: "text-fg-muted", text: () => "Dry run — proposed only, nothing evaluated" },
};

function ScoreChart({ runs, selected, onSelect }: { runs: EvalRun[]; selected: string | null; onSelect: (id: string) => void }) {
  const W = 640;
  const H = 220;
  const P = { l: 44, r: 16, t: 16, b: 32 };
  runs = runs.filter((r) => r.at && Number.isFinite(Date.parse(r.at)));
  if (!runs.length) return <p className="py-8 text-fg-secondary">No evaluation runs yet. “Evaluate tuning set” scores the editor against the gold set.</p>;
  const xs = runs.map((r) => Date.parse(r.at!));
  const x0 = Math.min(...xs);
  const x1 = Math.max(...xs) || x0 + 1;
  const lo = 0.4;
  const hi = 1;
  const X = (t: number) => P.l + ((t - x0) / Math.max(1, x1 - x0)) * (W - P.l - P.r);
  const Y = (v: number) => P.t + (1 - (v - lo) / (hi - lo)) * (H - P.t - P.b);
  const tuning = runs.filter((r) => r.split === "tuning");
  const path = tuning.map((r, i) => `${i ? "L" : "M"}${X(Date.parse(r.at!)).toFixed(1)},${Y(r.primary).toFixed(1)}`).join(" ");
  return (
    <svg viewBox={`0 0 ${W} ${H}`} className="w-full" role="img" aria-label={`Average primary score per run: ${runs.map((r) => `${r.id} ${pct(r.primary)}`).join(", ")}`}>
      {[0.4, 0.6, 0.8, 1].map((v) => (
        <g key={v}>
          <line x1={P.l} x2={W - P.r} y1={Y(v)} y2={Y(v)} stroke={color.line.subtle} />
          <text x={P.l - 8} y={Y(v) + 4} textAnchor="end" fontSize="11" fill={color.text.muted} fontFamily="JetBrains Mono">
            {pct(v)}
          </text>
        </g>
      ))}
      <path d={path} fill="none" stroke={color.text.primary} strokeWidth="2" />
      {runs.map((r) => {
        const cx_ = X(Date.parse(r.at!));
        const cy = Y(r.primary);
        const hold = r.split === "holdout";
        return (
          <g key={r.id} className="cursor-pointer" onClick={() => onSelect(r.id)} tabIndex={0} role="button" aria-label={`Run ${r.id}, ${r.split}, ${pct(r.primary)}`} onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && onSelect(r.id)}>
            <circle cx={cx_} cy={cy} r={selected === r.id ? 7 : 5} fill={hold ? color.status.info : color.text.primary} stroke={color.bg.base} strokeWidth="2" />
            <text x={cx_} y={H - 10} textAnchor="middle" fontSize="11" fill={color.text.muted}>
              {new Date(r.at!).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
            </text>
          </g>
        );
      })}
    </svg>
  );
}

function Families({ run }: { run: EvalRun }) {
  return (
    <ul className="space-y-2.5">
      {Object.entries(run.families).map(([k, v]) => (
        <li key={k} className="grid grid-cols-[90px_1fr_44px] items-center gap-3">
          <span className="capitalize text-fg-secondary">{k}</span>
          <span className="h-1 overflow-hidden rounded-full bg-bg-high">
            <span className="block h-full rounded-full bg-fg-secondary" style={{ width: pct(v) }} />
          </span>
          <Mono className="text-right text-fg-primary">{pct(v)}</Mono>
        </li>
      ))}
    </ul>
  );
}

/** C3: warn ↔ block. Block is offered only when calibration cleared the gate; every verdict is re-decided at once. */
function GateSwitch({ gate, onChanged }: { gate: CalibrationGate; onChanged: () => void }) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const canBlock = gate.mode === "block" || gate.promote_to_block;
  const next = gate.mode === "block" ? "warn" : "block";
  return (
    <span className="flex w-40 items-center justify-end gap-2">
      {err && <span className="truncate text-label text-st-fail" title={err}>{err}</span>}
      <Button
        variant="ghost"
        busy={busy}
        disabled={!canBlock}
        title={canBlock ? `Switch to ${next}` : "Calibration hasn't cleared this check to block yet"}
        aria-label={`${gateName(gate.name)}: ${gate.mode}${canBlock ? `, switch to ${next}` : ""}`}
        onClick={async () => {
          setBusy(true);
          setErr(null);
          try {
            await api.setGateMode(gate.name, next);
            onChanged();
          } catch (e) {
            setErr(friendlyError(e));
          } finally {
            setBusy(false);
          }
        }}
      >
        <span className={cx("text-meta", gate.mode === "block" ? "text-fg-primary" : "text-fg-muted")}>{gate.mode}</span>
      </Button>
    </span>
  );
}

/** 3b.2: ours vs the pro's reel. The judge's tally, how often it agrees with the owner, and the next blind pair. */
function Pairwise({ lab, onVoted }: { lab: Lab; onVoted: () => void }) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const pw = lab.pairwise;
  if (!pw || (!pw.last && !pw.pending.length)) return null;
  const next = pw.pending[0];
  const vote = async (choice: "A" | "B" | "same") => {
    if (!next) return;
    setBusy(true);
    setErr(null);
    try {
      await api.votePairwise(next.run, next.reel, choice);
      onVoted();
    } catch (e) {
      setErr(friendlyError(e));
    } finally {
      setBusy(false);
    }
  };
  return (
    <Panel title="Ours vs the pro (blind)">
      {pw.last && (
        <p className="text-fg-secondary">
          Judge, last run: {pw.last.win} win · {pw.last.tie} tie · {pw.last.loss} loss (asked both ways round; a flip counts as a tie).
          {" "}Agrees with your picks {pw.agreement.rate === null ? "— no picks yet" : `${pct(pw.agreement.rate)} of ${pw.agreement.n}`}. It
          stays out of the score until it agrees with you.
        </p>
      )}
      {next && (
        <>
          <p className="mt-3 text-meta text-fg-muted">Which reel is better? You aren't told which one the engine made. {pw.pending.length} to go.</p>
          <div className="mt-2 grid grid-cols-2 gap-3">
            {(["A", "B"] as const).map((side) => (
              <figure key={side}>
                <figcaption className="mb-1 text-label text-fg-primary">{side}</figcaption>
                <video src={api.pairwiseMediaUrl(next.run, next.reel, side)} controls playsInline className="aspect-[9/16] w-full rounded-control bg-black"
                       aria-label={`Reel ${side}`} />
              </figure>
            ))}
          </div>
          <div className="mt-3 flex gap-2">
            <Button busy={busy} onClick={() => vote("A")}>A is better</Button>
            <Button busy={busy} onClick={() => vote("same")}>Same</Button>
            <Button busy={busy} onClick={() => vote("B")}>B is better</Button>
          </div>
        </>
      )}
      {err && <div className="mt-2"><Notice tone="error">{err}</Notice></div>}
    </Panel>
  );
}

/** C5: which speech-to-text engine transcribes the owner's Hinglish clips best. */
function Bakeoff({ lab, onStarted }: { lab: Lab; onStarted: () => void }) {
  const api = useApi();
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const b = lab.bakeoff;
  if (!b) return null;
  const rows = Object.entries(b.latest?.summary ?? {});
  const cols = [...new Set(rows.flatMap(([, v]) => Object.keys(v)))].slice(0, 5);
  return (
    <Panel title="Speech-to-text bake-off">
      <p className="text-fg-secondary">
        Hindi and Hinglish use <Mono>{b.engines_now.hinglish ?? b.engines_now.hi ?? "?"}</Mono> until your own clips are scored. {b.samples} sample clip{b.samples === 1 ? "" : "s"} ready.
      </p>
      {rows.length > 0 && (
        <table className="mt-3 w-full text-meta">
          <thead>
            <tr className="text-fg-muted">
              <th className="text-left font-normal">Engine</th>
              {cols.map((c) => <th key={c} className="text-right font-normal">{c}</th>)}
            </tr>
          </thead>
          <tbody>
            {rows.map(([name, v]) => (
              <tr key={name}>
                <td className="text-fg-primary">{name}</td>
                {cols.map((c) => <td key={c} className="text-right font-mono">{typeof v[c] === "number" ? (v[c] as number).toFixed(3) : String(v[c] ?? "—")}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {b.latest && <p className="mt-2 text-label text-fg-muted">Last run {b.latest.at}</p>}
      <Button className="mt-3" icon="play" busy={busy} disabled={b.samples === 0} onClick={async () => {
        setBusy(true);
        setMsg(null);
        try {
          await api.labAction("bakeoff");
          setMsg({ tone: "ok", text: "Started — it runs in the background and shows up in Jobs." });
          onStarted();
        } catch (e) {
          setMsg({ tone: "error", text: friendlyError(e) });
        } finally {
          setBusy(false);
        }
      }}>
        Run the bake-off
      </Button>
      {b.samples === 0 && <p className="mt-2 text-meta text-fg-muted">Add clips to samples/hinglish/&lt;name&gt;/ (clip.mp4 + transcript.txt) first.</p>}
      {msg && <div className="mt-3"><Notice tone={msg.tone === "ok" ? "ok" : "error"}>{msg.text}</Notice></div>}
    </Panel>
  );
}

function Actions({ lab, onStarted }: { lab: Lab; onStarted: () => void }) {
  const api = useApi();
  const [budget, setBudget] = useState("30");
  const [busy, setBusy] = useState<string | null>(null);
  const [msg, setMsg] = useState<{ tone: "ok" | "error"; text: string } | null>(null);
  const run = async (key: string, action: "eval" | "calibrate" | "improve", body?: Record<string, unknown>) => {
    setBusy(key);
    setMsg(null);
    try {
      await api.labAction(action, body);
      setMsg({ tone: "ok", text: "Started — it runs in the background and shows up in Jobs." });
      onStarted();
    } catch (e) {
      setMsg({ tone: "error", text: friendlyError(e) });
    } finally {
      setBusy(null);
    }
  };
  return (
    <Panel title="Run">
      <div className="space-y-4">
        <div className="flex flex-wrap gap-2">
          <Button variant="primary" icon="play" busy={busy === "eval"} onClick={() => run("eval", "eval")}>
            Evaluate tuning set
          </Button>
          <Button icon="retry" busy={busy === "cal"} onClick={() => run("cal", "calibrate")}>
            Recalibrate
          </Button>
        </div>
        <div className="border-t border-line-subtle pt-5">
          <p className="text-section text-fg-primary">Self-improvement</p>
          <p className="mt-1 text-fg-secondary">Proposes knowledge changes overnight and keeps only the ones that score better on the tuning set. The budget is the number of reel edits it may run (each costs AI time).</p>
          <div className="mt-3 flex items-end gap-2">
            <Field label="Budget (reel runs)" htmlFor="budget">
              <TextInput id="budget" value={budget} onChange={(e) => setBudget(e.target.value)} inputMode="numeric" className="w-28 font-mono text-mono" />
            </Field>
            <Button icon="sparkle" busy={busy === "imp"} disabled={!(Number.isInteger(Number(budget)) && Number(budget) > 0)} onClick={() => run("imp", "improve", { budget: Number(budget) })}>
              Run improvement
            </Button>
          </div>
        </div>
        <div className="border-t border-line-subtle pt-5">
          <p className="flex items-center gap-2 text-section text-fg-primary">
            {lab.release_locked && <Icon name="lock" size={16} className="text-st-hold" />} Release check
          </p>
          <p className="mt-1 text-fg-secondary">Scores the held-out set once against the pass mark: 5 of 6 sendable, no wrongly sendable reel.</p>
          {lab.release_locked && <p className="mt-2 text-meta text-st-hold">Locked: {lab.lock_reason ?? "not allowed right now."}</p>}
          <Button className="mt-3" icon="lock" disabled={lab.release_locked} busy={busy === "rel"} onClick={() => run("rel", "eval", { release: true })}>
            Run release check
          </Button>
        </div>
        {msg && <Notice tone={msg.tone === "ok" ? "ok" : "error"}>{msg.text}</Notice>}
      </div>
    </Panel>
  );
}

export default function Quality() {
  const api = useApi();
  const q = useQuery(() => api.lab(), [api]);
  const [sel, setSel] = useState<string | null>(null);
  const lab = q.data;
  const runs = lab?.runs ?? [];
  const run = runs.find((r) => r.id === sel) ?? runs.at(-1);
  const cal = lab?.calibration;

  return (
    <div className="w-full px-8 py-8">
      <PageHeader title="Quality lab" subtitle="How good the editor is getting — and when it’s safe to send without checking every reel." />
      {q.error ? <Notice tone="error">{friendlyError(q.error)}</Notice> : null}
      {!lab ? (
        <Loading />
      ) : (
        <div className="grid grid-cols-12 gap-x-10 gap-y-6">
          <div className="col-span-12 xl:col-span-8">
            <Panel title="Scores" actions={<span className="flex items-center gap-4 text-meta text-fg-muted"><span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-fg-primary" />Tuning</span><span className="flex items-center gap-1.5"><span className="h-2 w-2 rounded-full bg-info" />Release (held out)</span></span>}>
              <div className="grid grid-cols-1 gap-6 lg:grid-cols-[1fr_260px]">
                <ScoreChart runs={runs} selected={run?.id ?? null} onSelect={setSel} />
                {run && (
                  <div>
                    <p className="text-label text-fg-muted">
                      Run <Mono className="text-fg-secondary">{run.id}</Mono> · {run.split}
                    </p>
                    <p className="mb-4 mt-1 font-mono text-timecode-lg tabular">{pct(run.primary)}</p>
                    <Families run={run} />
                  </div>
                )}
              </div>
            </Panel>
            <Panel title="Gold set" actions={<span className="text-meta text-fg-muted">{lab.gold.pairs} pairs · {lab.gold.tuning} tuning · {lab.gold.holdout} held out · {lab.gold.hinglish} Hinglish</span>}>
              <Table<GoldPair>
                caption="Gold set reference pairs"
                rows={lab.gold_pairs}
                rowKey={(r) => r.id}
                empty="No gold pairs yet (eval/manifest.yaml)."
                columns={[
                  { key: "id", label: "Pair", render: (r) => <Mono className="text-fg-primary">{r.id}</Mono> },
                  {
                    key: "s",
                    label: "Split",
                    render: (r) =>
                      r.split === "holdout" ? (
                        <span className="inline-flex items-center gap-1.5 text-fg-muted" title="Held-out pairs are scored only by Release check">
                          <Icon name="lock" size={14} /> Held out · locked
                        </span>
                      ) : (
                        <span className="text-fg-secondary">Tuning</span>
                      ),
                  },
                  { key: "l", label: "Language", render: (r) => <span className="text-fg-secondary">{r.language}</span> },
                  { key: "src", label: "Source", render: (r) => <span className="text-fg-secondary">{r.source || "—"}</span> },
                ]}
              />
            </Panel>
            <Panel title="Self-improvement history">
              {lab.improve_history.length === 0 && <p className="text-fg-secondary">No self-improvement runs yet.</p>}
              <ul className="divide-y divide-line-subtle">
                {lab.improve_history.map((h, i) => {
                  const o = OUTCOME[h.outcome] ?? OUTCOME.rejected;
                  return (
                    <li key={i} className="flex gap-3 py-3">
                      <span className={cx("mt-0.5 shrink-0", o.tone)}>
                        <Icon name={o.icon} size={16} />
                      </span>
                      <div className="min-w-0 flex-1">
                        <p className="font-mono text-mono text-fg-primary">{h.change || "(no change proposed)"}</p>
                        <p className={cx("mt-0.5 text-meta", o.tone)}>{o.text(h)}</p>
                      </div>
                      <span className="shrink-0 text-meta text-fg-muted">{h.at ? new Date(h.at).toLocaleDateString() : h.round !== null ? `round ${h.round + 1}` : ""}</span>
                    </li>
                  );
                })}
              </ul>
            </Panel>
          </div>
          <div className="col-span-12 xl:col-span-4">
            <Panel title="Calibration">
              {cal ? (
                <>
                  <div className="flex items-end justify-between">
                    <div>
                      <p className="text-label text-fg-muted">Reviewer agrees with you</p>
                      <p className="font-mono text-timecode-lg tabular">{pct(cal.agreement)}</p>
                      <p className="text-meta text-fg-muted">{cal.n_labels ? `over ${cal.n_labels} labels` : "no labels yet"}</p>
                    </div>
                    <span className={cx("flex items-center gap-2 text-label", cal.trusted ? "text-st-sendable" : "text-fg-secondary")}>
                      <span className={cx("h-2 w-2 rounded-full", cal.trusted ? "bg-st-sendable" : "bg-fg-muted")} aria-hidden="true" />
                      {cal.trusted ? "Trusted" : "Not trusted yet"}
                    </span>
                  </div>
                  {!cal.trusted && <p className="mt-2 text-meta text-fg-muted">Keep answering “Would you post this?” on reviews. Trust turns on when agreement is high enough.</p>}
                  <h3 className="mb-2 mt-5 text-label text-fg-muted">False alarms per check</h3>
                  {cal.rule && <p className="mb-2 text-meta text-fg-muted">Promotion rule: {cal.rule}</p>}
                  <ul className="space-y-2">
                    {cal.gates.map((g) => (
                      <li key={g.name} className="flex items-center gap-3" title={g.catch_rate !== null ? `Catches ${pct(g.catch_rate)} of its injected defects${g.promote_to_block ? " · ready to block" : ""}` : undefined}>
                        <span className="min-w-0 flex-1 truncate text-ui text-fg-primary">{gateName(g.name)}</span>
                        <Mono className={cx((g.false_alarm_rate ?? 0) > 0.2 ? "text-st-hold" : "text-fg-secondary")}>{pct(g.false_alarm_rate)}</Mono>
                        <GateSwitch gate={g} onChanged={q.reload} />
                      </li>
                    ))}
                  </ul>
                </>
              ) : (
                <p className="text-fg-secondary">No labels yet. Answer “Would you post this?” on a few reviews to start calibration.</p>
              )}
            </Panel>
            <Actions lab={lab} onStarted={q.reload} />
            <Pairwise lab={lab} onVoted={q.reload} />
            <Bakeoff lab={lab} onStarted={q.reload} />
            <Panel title="Listening test">
              <p className="text-fg-secondary">Blind A/B of free sound-effect, music and voice models against what we have today, before any of them is used in a reel.</p>
              <Link to="/studio/listening" className="mt-3 inline-flex text-ui text-info underline">Open the listening test</Link>
            </Panel>
            <Panel title="Cut check">
              <p className="text-fg-secondary">Blind: is each cut of the gold reels clipped, a click, or fine? Your answers set the clean-cut rule.</p>
              <Link to="/studio/cutcheck" className="mt-3 inline-flex text-ui text-info underline">Open the cut check</Link>
            </Panel>
          </div>
        </div>
      )}
    </div>
  );
}
