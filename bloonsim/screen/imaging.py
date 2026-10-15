"""Small numpy image helpers shared by the screen readers.  [IO]

Frames are ``numpy.uint8`` arrays of shape (H, W, 3), RGB. Sprites are (H, W, 4) RGBA (straight alpha). Resizing
uses Pillow (C code, fast enough for whole frames); everything else is numpy/scipy.
"""

from __future__ import annotations

from typing import Any

import numpy as np

Rect = tuple[int, int, int, int]  # x, y, w, h


def as_rgb(img: Any) -> np.ndarray:
    """Any HxWx{3,4} uint8 array (or a PIL image) -> contiguous HxWx3 uint8 RGB."""
    if not isinstance(img, np.ndarray):
        img = np.asarray(img.convert("RGB"))
    if img.ndim != 3 or img.shape[2] not in (3, 4):
        raise ValueError(f"expected HxWx3/4 image, got {img.shape}")
    if img.shape[2] == 4:
        img = img[:, :, :3]
    return np.ascontiguousarray(img, dtype=np.uint8)


def load_png(path: Any, mode: str = "RGB") -> np.ndarray:
    from PIL import Image

    with Image.open(path) as im:
        return np.asarray(im.convert(mode)).copy()


def save_png(path: Any, img: np.ndarray) -> None:
    from PIL import Image

    Image.fromarray(np.ascontiguousarray(img)).save(path)


def resize(img: np.ndarray, size: tuple[int, int], resample: str = "bilinear") -> np.ndarray:
    """Resize to ``size`` = (w, h). Works for HxW, HxWx3 and HxWx4 uint8 or float32 arrays."""
    from PIL import Image

    w, h = max(1, int(size[0])), max(1, int(size[1]))
    if img.shape[1] == w and img.shape[0] == h:
        return img
    rs = {"nearest": Image.NEAREST, "bilinear": Image.BILINEAR, "box": Image.BOX,
          "lanczos": Image.LANCZOS, "bicubic": Image.BICUBIC}[resample]
    if img.dtype == np.uint8:
        return np.asarray(Image.fromarray(img).resize((w, h), rs))
    if img.ndim == 2:
        return np.asarray(Image.fromarray(img.astype(np.float32), mode="F").resize((w, h), rs))
    chans = [np.asarray(Image.fromarray(img[:, :, c].astype(np.float32), mode="F").resize((w, h), rs))
             for c in range(img.shape[2])]
    return np.stack(chans, axis=2)


def rescale(img: np.ndarray, factor: float, resample: str = "bilinear") -> np.ndarray:
    h, w = img.shape[:2]
    return resize(img, (int(round(w * factor)), int(round(h * factor))), resample)


def gray(img: np.ndarray) -> np.ndarray:
    """Luma (Rec. 601) as float32 in 0..255."""
    f = img[..., :3].astype(np.float32)
    return f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114


def crop(img: np.ndarray, rect: Rect, pad_value: int = 0) -> np.ndarray:
    """``img[y:y+h, x:x+w]``; parts outside the image are padded with ``pad_value``."""
    x, y, w, h = (int(round(v)) for v in rect)
    H, W = img.shape[:2]
    if x >= 0 and y >= 0 and x + w <= W and y + h <= H:
        return img[y:y + h, x:x + w]
    out = np.full((max(0, h), max(0, w)) + img.shape[2:], pad_value, dtype=img.dtype)
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 > x0 and y1 > y0:
        out[y0 - y:y1 - y, x0 - x:x1 - x] = img[y0:y1, x0:x1]
    return out


def alpha_blit(dst: np.ndarray, src_rgba: np.ndarray, x: int, y: int) -> None:
    """Composite ``src_rgba`` onto ``dst`` (RGB uint8, in place) with its top-left at (x, y)."""
    h, w = src_rgba.shape[:2]
    H, W = dst.shape[:2]
    x0, y0, x1, y1 = max(0, x), max(0, y), min(W, x + w), min(H, y + h)
    if x1 <= x0 or y1 <= y0:
        return
    s = src_rgba[y0 - y:y1 - y, x0 - x:x1 - x].astype(np.float32)
    a = s[:, :, 3:4] / 255.0
    d = dst[y0:y1, x0:x1].astype(np.float32)
    dst[y0:y1, x0:x1] = np.clip(d * (1.0 - a) + s[:, :, :3] * a, 0, 255).astype(np.uint8)


def rgb_to_hsv(img: np.ndarray) -> np.ndarray:
    """HxWx3 uint8 -> float32 H in [0,1), S, V in [0,1]."""
    f = img[..., :3].astype(np.float32) / 255.0
    r, g, b = f[..., 0], f[..., 1], f[..., 2]
    mx = f.max(axis=-1)
    mn = f.min(axis=-1)
    d = mx - mn
    h = np.zeros_like(mx)
    nz = d > 1e-6
    rm = nz & (mx == r)
    gm = nz & (mx == g) & ~rm
    bm = nz & ~rm & ~gm
    h[rm] = ((g - b)[rm] / d[rm]) % 6.0
    h[gm] = (b - r)[gm] / d[gm] + 2.0
    h[bm] = (r - g)[bm] / d[bm] + 4.0
    h = h / 6.0
    s = np.where(mx > 1e-6, d / np.maximum(mx, 1e-6), 0.0)
    return np.stack([h, s, mx], axis=-1).astype(np.float32)


def add_noise(img: np.ndarray, sigma: float, rng: np.random.Generator) -> np.ndarray:
    n = rng.normal(0.0, sigma, img.shape)
    return np.clip(img.astype(np.float32) + n, 0, 255).astype(np.uint8)
