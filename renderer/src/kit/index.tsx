// The motion track (props.motion, engine reel.motion): one component per kit kind, drawn above the captions.
// keyword_swap is drawn by the captions (CaptionWord.face / color), not here.
import React from "react";
import { useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { Burst } from "./burst";
import { IconPop } from "./icon_pop";
import { KineticStack } from "./kinetic_stack";
import { Mark } from "./mark";
import { NumberTiles } from "./number_tiles";
import { OrbitRing } from "./orbit_ring";
import { PathTrail } from "./path_trail";

// One component per kind the engine draws (reel.motion.DRAWN); an unknown kind draws nothing. Each reads only its
// MotionEvent and the global props (faces, safe zones, size) and paints inside the boxes the engine gave it.
const KIT: Record<string, React.FC<{ m: MotionEvent; p: OverlayProps }>> = {
  kinetic_stack: KineticStack,
  number_tiles: NumberTiles,
  icon_pop: IconPop,
  mark: Mark,
  orbit_ring: OrbitRing,
  path_trail: PathTrail,
  burst: Burst,
};

export const MotionLayer: React.FC<{ events: MotionEvent[]; p: OverlayProps }> = ({ events, p }) => {
  const f = useCurrentFrame();
  return (
    <>
      {events.filter((m) => f >= m.start_f && f < m.end_f).map((m) => {
        const C = KIT[m.kind];
        return C ? <C key={m.id} m={m} p={p} /> : null;
      })}
    </>
  );
};
