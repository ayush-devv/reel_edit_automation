// The motion track (props.motion, engine reel.motion): one component per kit kind, drawn above the captions.
// keyword_swap is drawn by the captions (CaptionWord.face / color), not here.
import React from "react";
import { useCurrentFrame } from "remotion";
import { MotionEvent, OverlayProps } from "../types";
import { KineticStack } from "./kinetic_stack";
import { NumberTiles } from "./number_tiles";

// TODO(part B): icon_pop, mark, orbit_ring, path_trail, burst. They compile and validate, but the validator refuses them
// (reel.motion.DRAWN) until a component here draws them; an unknown kind draws nothing.
const KIT: Record<string, React.FC<{ m: MotionEvent; p: OverlayProps }>> = {
  kinetic_stack: KineticStack,
  number_tiles: NumberTiles,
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
