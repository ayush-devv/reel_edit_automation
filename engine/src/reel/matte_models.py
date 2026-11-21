"""The person matte for speaker cut-outs (P2, docs/product/fx-footage.md §7 Sources and choices).

MODNet (ZHKKKe/MODNet: code and weights Apache-2.0; ONNX export Xenova/modnet, Apache-2.0), a trimap-free portrait
matting network: a real alpha matte (hair strands, beard, glasses arms), every frame, about 0.2 s per 1080×1920 frame
on this Mac's CPU at its 512-px working size. reel.cutout refines it against the frame and smooths it over time.

Chosen over (measured on gold frames, 2026-11-21):
- the MediaPipe selfie segmenter (used for the hook title behind the speaker): a 256-px mask with a 20–60 px halo of
  the old background on dark sets — not good enough to cut someone out;
- BiRefNet-lite (MIT): edges as clean as MODNet's, but 19–40 s a frame on the CPU (its ONNX graph's deformable
  convolutions don't compile for CoreML), so only usable on keyframes carried by optical flow (~2 min per 3 s window).

The weights are fetched once into the model cache (sha256-pinned), like the MediaPipe models; licence row:
assets/licenses/registry.yaml `sources` "MODNet (ZHKKKe), ONNX by Xenova".
"""

from __future__ import annotations

import hashlib
import os
import ssl
import urllib.request
from pathlib import Path

import numpy as np

MODNET_URL = "https://huggingface.co/Xenova/modnet/resolve/main/onnx/model.onnx"
MODNET_SHA256 = "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9"
MODNET_FILE = "modnet.onnx"
REF = 512  # MODNet's working size (short side), multiples of 32


class MatteUnavailable(RuntimeError):
    pass


def _model_dir() -> Path:
    from reel.perception.visual import MODEL_DIR

    return MODEL_DIR


def modnet_path(fetch: bool = True) -> Path:
    """The MODNet weights in the model cache, downloaded (26 MB, sha256-checked) on first use."""
    d = _model_dir()
    path = d / MODNET_FILE
    if path.exists() or not fetch:
        return path
    d.mkdir(parents=True, exist_ok=True)
    ctx = ssl.create_default_context(cafile=os.environ.get("SSL_CERT_FILE") or None)
    tmp = path.with_suffix(".tmp")
    h = hashlib.sha256()
    try:
        with urllib.request.urlopen(MODNET_URL, context=ctx, timeout=120) as r, open(tmp, "wb") as f:  # noqa: S310 — fixed https URL
            while chunk := r.read(1 << 20):
                h.update(chunk)
                f.write(chunk)
    except OSError as exc:
        tmp.unlink(missing_ok=True)
        raise MatteUnavailable(f"MODNet weights could not be downloaded ({exc})") from exc
    if h.hexdigest() != MODNET_SHA256:
        tmp.unlink(missing_ok=True)
        raise MatteUnavailable("MODNet weights: sha256 mismatch, not installed")
    tmp.replace(path)
    return path


def fingerprint() -> str:
    """What the cut-out's matte depends on (the render hash, only for reels with cut-outs)."""
    return f"modnet:{MODNET_SHA256[:16]}"


class MODNet:
    name = "modnet"

    def __init__(self, path: Path | None = None):
        import onnxruntime as ort

        so = ort.SessionOptions()
        so.log_severity_level = 3
        self.sess = ort.InferenceSession(str(path or modnet_path()), so, providers=["CPUExecutionProvider"])
        self.inp = self.sess.get_inputs()[0].name

    def one(self, rgb: np.ndarray) -> np.ndarray:
        import cv2

        h, w = rgb.shape[:2]
        sc = REF / min(h, w)
        nh, nw = max(32, int(round(h * sc / 32)) * 32), max(32, int(round(w * sc / 32)) * 32)
        x = cv2.resize(rgb, (nw, nh), interpolation=cv2.INTER_AREA).astype(np.float32) / 127.5 - 1.0
        return self.sess.run(None, {self.inp: x.transpose(2, 0, 1)[None]})[0][0, 0].astype(np.float32)

    def __call__(self, frames: list[np.ndarray]) -> list[np.ndarray]:
        return [self.one(f) for f in frames]


def segmenter(_fps: float = 30.0) -> MODNet:
    return MODNet()
