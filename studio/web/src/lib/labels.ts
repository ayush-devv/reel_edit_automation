// §2a label reasons, in the engine's order (reel/labels.py REASONS). The live API also returns them; this copy keeps
// the form usable before the label view loads and lets the mock answer the same way.
import type { LabelReason } from "../api/types";

export const LABEL_REASONS: readonly LabelReason[] = ["hook", "story", "pacing", "cuts_audio", "captions", "graphics", "look", "sound_music", "other"];

export const LABEL_REASON_TEXT: Record<LabelReason, string> = {
  hook: "Hook",
  story: "Story",
  pacing: "Pacing",
  cuts_audio: "Cuts / clipped audio",
  captions: "Captions",
  graphics: "Graphics / titles",
  look: "Look / framing",
  sound_music: "Sound effects / music",
  other: "Other",
};
