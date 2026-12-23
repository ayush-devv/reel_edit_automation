// The composition a directed scene renders through (engine reel.design writes one tiny entry file per scene that calls
// `directedRoot(Scene)`). Composition id `Directed`: opaque, the reel's size and fps, exactly duration_f frames.
import React from "react";
import { AbsoluteFill, Composition } from "remotion";
import { DIRECTED_EMPTY, DirectedProps, Provider } from "./index";

export function directedRoot(Scene: React.FC): React.FC {
  const Comp: React.FC<DirectedProps> = (p) => (
    <Provider value={p}>
      <AbsoluteFill style={{ backgroundColor: p.look?.bg ?? "#0B0C10", overflow: "hidden" }}>
        <Scene />
      </AbsoluteFill>
    </Provider>
  );
  return () => (
    <Composition
      id="Directed"
      component={Comp}
      defaultProps={DIRECTED_EMPTY}
      durationInFrames={DIRECTED_EMPTY.duration_f}
      fps={DIRECTED_EMPTY.fps}
      width={DIRECTED_EMPTY.width}
      height={DIRECTED_EMPTY.height}
      calculateMetadata={({ props }: { props: DirectedProps }) => ({
        durationInFrames: Math.max(1, props.duration_f),
        fps: props.fps,
        width: props.width,
        height: props.height,
      })}
    />
  );
}
