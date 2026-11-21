// The coverage-first scene kit (engine reel.scene_kit): composition `Scene` renders ONE designed full-screen scene, opaque,
// at the reel's size and fps, for exactly duration_f frames. The engine caches the file by the hash of these props.
import React from "react";
import { AbsoluteFill } from "remotion";
import { SceneProps } from "./common";
import { IconScene } from "./icon_scene";
import { ListScene } from "./list_scene";
import { QuoteScene } from "./quote_scene";
import { StatScene } from "./stat_scene";
import { TypeScene } from "./type_scene";

export const SceneComp: React.FC<SceneProps> = (p) => {
  const s = p.scene;
  return (
    <AbsoluteFill style={{ backgroundColor: "#0C0D11", overflow: "hidden" }}>
      {s.kind === "type_scene" ? <TypeScene s={s} /> : null}
      {s.kind === "quote_scene" ? <QuoteScene s={s} /> : null}
      {s.kind === "list_scene" ? <ListScene s={s} /> : null}
      {s.kind === "icon_scene" ? <IconScene s={s} p={p} /> : null}
      {s.kind === "stat_scene" ? <StatScene s={s} /> : null}
    </AbsoluteFill>
  );
};

export const SCENE_EMPTY: SceneProps = {
  fps: 30, width: 1080, height: 1920, duration_f: 60,
  scene: { id: "demo", kind: "type_scene", text: "", items: [], reveal_f: [], value: 0, count_f: 0, style: "dark", color: "#FFD400", accent: "#FFD400",
    words: [{ text: "Show", f: 2, end_f: 10, key: false }, { text: "each", f: 10, end_f: 18, key: false }, { text: "line", f: 18, end_f: 30, key: true }], index: 0 },
};
