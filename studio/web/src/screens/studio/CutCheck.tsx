// §1c cut check: 1.5 s snippets around cuts of the gold reels, one at a time, with sound. The owner answers
// Clipped / Click / Fine (keys 1 / 2 / 3). Blind: the page never learns which cuts the old gate flagged or what the
// new rule measured; `reel cutcheck summary` compares them with these answers.
import { useCallback, useEffect, useRef, useState } from "react";
import { useApi } from "../../api/context";
import { friendlyError } from "../../api/errors";
import type { CutAnswer } from "../../api/types";
import { PageHeader } from "../../components/Shell";
import { Button, Loading, Mono, Notice, Panel } from "../../components/ui";
import { useQuery } from "../../hooks/useQuery";

const ANSWERS: { value: CutAnswer; label: string; key: string; hint: string }[] = [
  { value: "clipped", label: "Clipped", key: "1", hint: "a word or breath is cut off" },
  { value: "click", label: "Click", key: "2", hint: "a click, pop or jump in the sound" },
  { value: "fine", label: "Fine", key: "3", hint: "nothing wrong at the cut" },
];

function typing(t: EventTarget | null): boolean {
  const el = t as HTMLElement | null;
  return !!el && (el.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(el.tagName));
}

export default function CutCheck() {
  const api = useApi();
  const q = useQuery(() => api.cutCheck(), [api]);
  const [pos, setPos] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const video = useRef<HTMLVideoElement>(null);
  const data = q.data;
  const snippets = data?.snippets ?? [];
  const firstOpen = snippets.findIndex((s) => !s.answer);
  const cur = pos ?? (firstOpen >= 0 ? firstOpen : null);
  const snippet = cur !== null ? snippets[cur] : undefined;

  const vote = useCallback(async (answer: CutAnswer) => {
    if (!snippet || busy) return;
    setBusy(true);
    setErr(null);
    try {
      await api.voteCutCheck(snippet.id, answer);
      const next = snippets.map((s) => (s.id === snippet.id ? { ...s, answer } : s));
      q.setData((d) => (d ? { ...d, snippets: next, answered: next.filter((s) => s.answer).length } : d));
      // Going back over answered snippets (Back, "go through them again"): step to the next one in order. Otherwise the
      // next unanswered snippet after this one, else the first unanswered; null = done when nothing is left.
      const here = cur ?? 0;
      const after = next.findIndex((s, i) => i > here && !s.answer);
      const any = next.findIndex((s) => !s.answer);
      setPos(snippet.answer ? (here + 1 < next.length ? here + 1 : null) : after >= 0 ? after : any >= 0 ? any : null);
    } catch (e) {
      setErr(friendlyError(e));
    } finally {
      setBusy(false);
    }
  }, [api, busy, cur, q, snippet, snippets]);

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.repeat || e.metaKey || e.ctrlKey || e.altKey || typing(e.target)) return;
      const a = ANSWERS.find((x) => x.key === e.key);
      if (a) {
        e.preventDefault();
        void vote(a.value);
      } else if (e.key === "r" && video.current) {
        video.current.currentTime = 0;
        void video.current.play().catch(() => undefined);
      }
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [vote]);

  return (
    <div className="w-full px-8 py-8">
      <PageHeader title="Cut check" subtitle="Listen to each cut with sound on: is a word clipped, is there a click, or is it fine?" />
      {q.error ? (
        <Notice tone="error">{friendlyError(q.error)}</Notice>
      ) : !data ? (
        <Loading />
      ) : !data.ready || data.total === 0 ? (
        <Panel title="Nothing prepared yet">
          <p className="text-fg-secondary">
            Run <Mono>reel cutcheck prepare --gold</Mono> first (from the same checkout as this Studio). It cuts about 40 short snippets from the
            gold reels into <Mono>eval/cutcheck/</Mono>; then reload this page.
          </p>
        </Panel>
      ) : (
        <div className="grid grid-cols-12 gap-x-10 gap-y-6">
          <div className="col-span-12 xl:col-span-7">
            <Panel title={snippet ? `Snippet ${(cur ?? 0) + 1} of ${data.total}` : "All snippets answered"}>
              {snippet ? (
                <>
                  <video key={snippet.id} ref={video} src={api.cutCheckMediaUrl(snippet.file)} controls autoPlay playsInline
                         className="mx-auto max-h-[60vh] rounded bg-black" aria-label={`Snippet ${(cur ?? 0) + 1}`} />
                  <p className="mt-3 text-meta text-fg-muted">The cut is in the middle of the snippet. Press R to play it again.</p>
                  <div className="mt-4 flex flex-wrap gap-2">
                    {ANSWERS.map((a) => (
                      <Button key={a.value} variant={snippet.answer === a.value ? "primary" : undefined} busy={busy} onClick={() => vote(a.value)}
                              aria-keyshortcuts={a.key} title={a.hint}>
                        {a.label} <span className="ml-1 font-mono text-fg-muted">{a.key}</span>
                      </Button>
                    ))}
                    <Button disabled={busy || !cur} onClick={() => setPos(Math.max(0, (cur ?? 0) - 1))}>Back</Button>
                  </div>
                  {snippet.answer && <p className="mt-2 text-label text-fg-muted">You answered “{snippet.answer}”; a new answer replaces it.</p>}
                </>
              ) : (
                <>
                  <p className="text-fg-secondary">
                    Every snippet has an answer. <Mono>reel cutcheck summary</Mono> compares them with the old gate and the new rule.
                  </p>
                  <Button className="mt-3" onClick={() => setPos(0)}>Go through them again</Button>
                </>
              )}
              {err && <div className="mt-3"><Notice tone="error">{err}</Notice></div>}
            </Panel>
          </div>
          <div className="col-span-12 xl:col-span-5">
            <Panel title="Progress">
              <p className="text-ui text-fg-primary">{data.answered} of {data.total} answered</p>
              <ul className="mt-3 space-y-1 text-meta text-fg-secondary">
                {ANSWERS.map((a) => (
                  <li key={a.value}><span className="font-mono">{a.key}</span> {a.label}: {a.hint}</li>
                ))}
              </ul>
            </Panel>
          </div>
        </div>
      )}
    </div>
  );
}
