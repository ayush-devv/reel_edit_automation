// Sound from motion: each kit kind's sound cues and the animation lengths they land on. The engine places the cues as sfx
// clips in the base mix (reel.compile.motion_cues); the kit animates from the same numbers, so a sparkle lands when the
// ring closes. The literal below is JSON and must equal reel.motion.cues_json() (engine/tests/test_motion.py checks).
export const KIT = {
  "timing_ms": {"mark_draw": 350, "ring_draw": 600, "burst_fly": 450, "trail_tail": 300},
  "cues": {
    "kinetic_stack": [{"role": "land", "at": "last_reveal", "ms": 0}],
    "number_tiles": [{"role": "note", "at": "reveal", "ms": 0}, {"role": "whoosh", "at": "dock", "ms": 200}],
    "icon_pop": [{"role": "tick", "at": "start", "ms": 0}],
    "mark": [{"role": "scratch", "at": "start", "ms": 0}],
    "orbit_ring": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "sparkle", "at": "start", "ms": 600}],
    "path_trail": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "tick", "at": "last_reveal", "ms": 0}],
    "burst": [{"role": "land", "at": "start", "ms": 0}, {"role": "sparkle", "at": "start", "ms": 450}],
    "type_scene": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "land", "at": "last_reveal", "ms": 0}],
    "list_scene": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "note", "at": "reveal", "ms": 0}],
    "icon_scene": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "tick", "at": "reveal", "ms": 0}],
    "stat_scene": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "land", "at": "last_reveal", "ms": 0}, {"role": "sparkle", "at": "last_reveal", "ms": 200}],
    "quote_scene": [{"role": "whoosh", "at": "start", "ms": 0}, {"role": "scratch", "at": "reveal", "ms": 0}],
    "custom_scene": []
  }
} as const;

/** A kit animation length in frames, rounded like the engine's cue offsets (timebase.us_to_frame, nearest). */
export const msFrames = (key: keyof typeof KIT.timing_ms, fps: number) => Math.max(1, Math.floor((KIT.timing_ms[key] / 1000) * fps + 0.5));
