import React from "react";
import { Composition } from "remotion";
import { Overlay } from "./Overlay";
import { SCENE_EMPTY, SceneComp } from "./scenes";
import { SceneProps } from "./scenes/common";
import { EMPTY, OverlayProps } from "./types";

export const Root: React.FC = () => (
  <>
    <Composition
      id="Overlay"
      component={Overlay}
      defaultProps={EMPTY}
      durationInFrames={EMPTY.duration_f}
      fps={EMPTY.fps}
      width={EMPTY.width}
      height={EMPTY.height}
      calculateMetadata={({ props }: { props: OverlayProps }) => ({
        durationInFrames: props.duration_f,
        fps: props.fps,
        width: props.width,
        height: props.height,
      })}
    />
    {/* coverage-first: one designed full-screen scene (engine reel.scene_kit), opaque, exactly duration_f frames */}
    <Composition
      id="Scene"
      component={SceneComp}
      defaultProps={SCENE_EMPTY}
      durationInFrames={SCENE_EMPTY.duration_f}
      fps={SCENE_EMPTY.fps}
      width={SCENE_EMPTY.width}
      height={SCENE_EMPTY.height}
      calculateMetadata={({ props }: { props: SceneProps }) => ({
        durationInFrames: Math.max(1, props.duration_f),
        fps: props.fps,
        width: props.width,
        height: props.height,
      })}
    />
  </>
);
