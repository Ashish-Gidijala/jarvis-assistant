"""Image studio: create images (thumbnails, posters, wallpapers, logos, art) and edit photos by voice.

Generation: Pollinations (free, no key; only the TEXT prompt leaves the laptop; free tier = 1 image / 45 s and a
small "pollinations.ai" mark). Editing runs LOCALLY - your photos never leave the laptop: background removal
(rembg, on-device AI), new AI backgrounds, blur, crop/resize, colour, filters, text overlays, upscaling.
Saved in Pictures\\JARVIS Studio.
"""
import io
import json
import os
import re
import threading
import time
import urllib.parse
from pathlib import Path

import httpx
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

import config
from core import events
from core.tools import tool

OUT = Path.home() / "Pictures" / "JARVIS Studio"
SIZES = {"thumbnail": (1280, 720), "wallpaper": (1920, 1080), "poster": (1080, 1350), "square": (1080, 1080),
         "story": (1080, 1920), "logo": (1024, 1024), "photo": (1280, 853), "art": (1080, 1080), "banner": (1584, 396)}
_last = {"path": None, "gen_at": 0.0}
_gen_lock = threading.Lock()
_rembg = {"session": None, "t": 0.0}


# ---------------------------------------------------------------- generation
def _enhance_prompt(desc: str, purpose: str) -> str:
    from core.brain import quick_llm
    try:
        p = quick_llm(f"Write ONE detailed image-generation prompt (max 70 words) for: '{desc}'. Purpose: {purpose}. "
                      "Describe subject, composition, lighting, style, colours, camera/lens if photographic. "
                      + ("Leave clean empty space for a title (text will be added separately). " if purpose in
                         ("thumbnail", "poster", "banner") else "") +
                      "NO text, letters or words in the image. Output only the prompt.")
        p = p.strip().strip('"')
        return p if 10 < len(p) < 700 else desc
    except Exception:
        return desc


def _pollinations(prompt: str, w: int, h: int, seed: int | None = None) -> Image.Image:
    """Free image generation. Waits out the free tier's 1-image-per-45s limit."""
    with _gen_lock:
        wait = 46 - (time.time() - _last["gen_at"])
        if wait > 0:
            events.progress(f"One moment - the free image service allows one picture every 45 seconds.")
            time.sleep(wait)
        url = (f"https://image.pollinations.ai/prompt/{urllib.parse.quote(prompt)}?width={w}&height={h}"
               f"&model=flux&nologo=true&seed={seed if seed is not None else int(time.time()) % 100000}")
        for attempt in range(3):
            r = httpx.get(url, timeout=150, follow_redirects=True)
            _last["gen_at"] = time.time()
            if r.status_code == 402 or (r.status_code == 429):
                m = re.search(r"after (\d+)s", r.text)
                time.sleep(int(m.group(1)) + 2 if m else 46)
                continue
            r.raise_for_status()
            return Image.open(io.BytesIO(r.content)).convert("RGB")
    raise RuntimeError("the free image service is busy - try again in a minute")


def _fit(img: Image.Image, size: tuple[int, int]) -> Image.Image:
    return ImageOps.fit(img, size, Image.LANCZOS, centering=(0.5, 0.45))


# ---------------------------------------------------------------- text overlays
def _font(size: int, bold: bool = True):
    names = (["seguibl.ttf", "impact.ttf", "arialbd.ttf"] if bold else ["segoeui.ttf", "arial.ttf"])
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, max_w: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = f"{cur} {w}".strip()
        if draw.textlength(t, font=font) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    return lines + ([cur] if cur else [])


def add_text(img: Image.Image, title: str, subtitle: str = "", position: str = "auto", style: str = "bold",
             colour: str = "#ffffff", accent: str = "#ffd23f") -> Image.Image:
    """Big readable title (stroke + shadow + gradient scrim), optional subtitle."""
    img = img.convert("RGBA")
    W, H = img.size
    draw = ImageDraw.Draw(img)
    pos = position if position != "auto" else ("left" if W > H * 1.3 else "bottom")
    max_w = int(W * (0.55 if pos == "left" else 0.86))
    size = int(min(W, H) * (0.16 if W > H else 0.11))
    font = _font(size)
    lines = _wrap(draw, title.upper() if style == "bold" else title, font, max_w)
    while len(lines) > 3 and size > 24:
        size = int(size * 0.88)
        font = _font(size)
        lines = _wrap(draw, title.upper() if style == "bold" else title, font, max_w)
    sub_font = _font(max(18, int(size * 0.38)), bold=False)
    line_h = int(size * 1.08)
    block_h = line_h * len(lines) + (int(size * 0.6) if subtitle else 0)
    scrim = Image.new("RGBA", img.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(scrim)
    if pos == "left":
        x0, y0 = int(W * 0.05), (H - block_h) // 2
        for i in range(int(W * 0.7)):
            sd.line([(i, 0), (i, H)], fill=(0, 0, 0, int(170 * (1 - i / (W * 0.7)))))
    elif pos == "top":
        x0, y0 = int(W * 0.07), int(H * 0.06)
        for i in range(int(H * 0.45)):
            sd.line([(0, i), (W, i)], fill=(0, 0, 0, int(170 * (1 - i / (H * 0.45)))))
    else:
        x0, y0 = int(W * 0.07), H - block_h - int(H * 0.07)
        for i in range(int(H * 0.5)):
            sd.line([(0, H - i), (W, H - i)], fill=(0, 0, 0, int(190 * (1 - i / (H * 0.5)))))
    img = Image.alpha_composite(img, scrim)
    draw = ImageDraw.Draw(img)
    y = y0
    for i, ln in enumerate(lines):
        fill = accent if (i == len(lines) - 1 and len(lines) > 1 and style == "bold") else colour
        draw.text((x0 + 4, y + 5), ln, font=font, fill=(0, 0, 0, 160))                       # shadow
        draw.text((x0, y), ln, font=font, fill=fill, stroke_width=max(2, size // 22), stroke_fill="#000000")
        y += line_h
    if subtitle:
        draw.text((x0, y + int(size * 0.1)), subtitle, font=sub_font, fill="#e8e8e8", stroke_width=2, stroke_fill="#000")
    return img.convert("RGB")


# ---------------------------------------------------------------- local editing
SEG_MODEL = config.ROOT / "models" / "isnet-general-use.onnx"
SEG_URL = "https://github.com/danielgatis/rembg/releases/download/v0.0.0/isnet-general-use.onnx"


def _seg_session():
    """IS-Net background segmentation (runs on the laptop via onnxruntime; ~170 MB, downloaded once)."""
    import onnxruntime as ort
    if _rembg["session"] is None:
        if not SEG_MODEL.exists():
            events.progress("Downloading the background-removal model once - about 170 megabytes.")
            tmp = SEG_MODEL.with_suffix(".part")
            with httpx.stream("GET", SEG_URL, follow_redirects=True, timeout=600) as r:
                r.raise_for_status()
                with open(tmp, "wb") as f:
                    for chunk in r.iter_bytes(1 << 20):
                        f.write(chunk)
            tmp.replace(SEG_MODEL)
        _rembg["session"] = ort.InferenceSession(str(SEG_MODEL), providers=["CPUExecutionProvider"])
    _rembg["t"] = time.time()

    def unload():                                       # free the RAM when idle (laptop RAM is tight)
        time.sleep(300)
        if time.time() - _rembg["t"] >= 299:
            _rembg["session"] = None
    threading.Thread(target=unload, daemon=True).start()
    return _rembg["session"]


def cut_out(img: Image.Image) -> Image.Image:
    """Subject on a transparent background."""
    import numpy as np
    sess = _seg_session()
    rgb = img.convert("RGB")
    x = np.asarray(rgb.resize((1024, 1024), Image.LANCZOS), dtype=np.float32) / 255.0
    x = (x - 0.5) / 1.0
    x = x.transpose(2, 0, 1)[None]
    out = sess.run(None, {sess.get_inputs()[0].name: x})[0][0, 0]
    out = (out - out.min()) / (out.max() - out.min() + 1e-8)
    mask = Image.fromarray((out * 255).astype("uint8")).resize(rgb.size, Image.LANCZOS)
    mask = mask.filter(ImageFilter.GaussianBlur(0.8))
    rgba = rgb.copy()
    rgba.putalpha(mask)
    return rgba


def _harmonize(fg: Image.Image, bg: Image.Image) -> Image.Image:
    """Nudge the cut-out's brightness and colour towards the new background so it looks lit by the same scene."""
    import numpy as np
    f = np.asarray(fg).astype(np.float32)
    b = np.asarray(bg.convert("RGB").resize((64, 64))).astype(np.float32)
    alpha = f[..., 3:] / 255.0
    rgb = f[..., :3]
    w = alpha[..., 0] > 0.5
    if w.sum() < 100:
        return fg
    fl, bl = rgb[w].mean(), b.mean()
    gain = float(np.clip((bl / max(fl, 1)) ** 0.5, 0.72, 1.1))
    tint = b.reshape(-1, 3).mean(0)
    out = rgb * gain * 0.88 + tint * 0.12
    return Image.fromarray(np.concatenate([np.clip(out, 0, 255), f[..., 3:]], -1).astype("uint8"), "RGBA")


def _apply(img: Image.Image, op: dict) -> Image.Image:
    kind = op.get("op")
    if kind == "remove_background":
        return cut_out(img)
    if kind in ("replace_background", "blur_background"):
        fg = cut_out(img)
        if kind == "blur_background":
            bg = img.convert("RGB").filter(ImageFilter.GaussianBlur(radius=max(6, img.width // 80)))
        else:
            prompt = _enhance_prompt(op.get("prompt", "a beautiful scenic background"), "photo background")
            prompt += ", background plate, no people, shallow depth of field, matching natural lighting"
            bg = _fit(_pollinations(prompt, min(1600, img.width), min(1600, img.height)), img.size)
            fg = _harmonize(fg, bg)
        bg = bg.convert("RGBA")
        bg.alpha_composite(fg)
        return bg.convert("RGB")
    if kind == "crop":
        w, h = SIZES.get(op.get("format", ""), (img.width, img.height))
        if op.get("aspect"):
            a, b = (float(x) for x in str(op["aspect"]).split(":"))
            w, h = img.width, int(img.width * b / a)
        return _fit(img, (w, h))
    if kind == "resize":
        s = float(op.get("scale", 1))
        return img.resize((int(img.width * s), int(img.height * s)), Image.LANCZOS)
    if kind == "upscale":
        big = img.resize((img.width * 2, img.height * 2), Image.LANCZOS)
        return big.filter(ImageFilter.UnsharpMask(radius=2, percent=80, threshold=2))
    if kind == "adjust":
        out = img.convert("RGB")
        for k, enh in (("brightness", ImageEnhance.Brightness), ("contrast", ImageEnhance.Contrast),
                       ("saturation", ImageEnhance.Color), ("sharpness", ImageEnhance.Sharpness)):
            if op.get(k) is not None:
                out = enh(out).enhance(float(op[k]))
        return out
    if kind == "filter":
        name = op.get("name", "")
        rgb = img.convert("RGB")
        if name in ("grayscale", "black and white", "bw"):
            return ImageOps.grayscale(rgb).convert("RGB")
        if name == "sepia":
            g = ImageOps.grayscale(rgb)
            return ImageOps.colorize(g, "#2e1f0f", "#f5e3c3")
        if name in ("vintage", "warm"):
            r, gch, b = rgb.split()
            return Image.merge("RGB", (r.point(lambda v: min(255, v * 1.08)), gch, b.point(lambda v: v * 0.88)))
        if name in ("cool", "cinematic"):
            r, gch, b = rgb.split()
            out = Image.merge("RGB", (r.point(lambda v: v * 0.92), gch, b.point(lambda v: min(255, v * 1.1))))
            return ImageEnhance.Contrast(out).enhance(1.15)
        if name in ("cartoon", "sketch", "painting"):
            import cv2
            import numpy as np
            a = cv2.cvtColor(np.array(rgb), cv2.COLOR_RGB2BGR)
            if name == "sketch":
                g, _ = cv2.pencilSketch(a, sigma_s=60, sigma_r=0.07, shade_factor=0.05)
                return Image.fromarray(g).convert("RGB")
            res = cv2.stylization(a, sigma_s=60, sigma_r=0.45) if name == "painting" else \
                cv2.edgePreservingFilter(a, flags=1, sigma_s=60, sigma_r=0.4)
            if name == "cartoon":
                edges = cv2.adaptiveThreshold(cv2.medianBlur(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), 7), 255,
                                              cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY, 9, 2)
                res = cv2.bitwise_and(res, res, mask=edges)
            return Image.fromarray(cv2.cvtColor(res, cv2.COLOR_BGR2RGB))
        if name == "vignette":
            w, h = rgb.size
            mask = Image.new("L", (w, h), 0)
            ImageDraw.Draw(mask).ellipse([-w * 0.15, -h * 0.15, w * 1.15, h * 1.15], fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 6))
            return Image.composite(rgb, Image.new("RGB", rgb.size, "black"), mask)
        if name == "blur":
            return rgb.filter(ImageFilter.GaussianBlur(4))
        return rgb
    if kind == "rotate":
        return img.rotate(-float(op.get("degrees", 90)), expand=True)
    if kind == "flip":
        return ImageOps.mirror(img) if op.get("direction", "horizontal") == "horizontal" else ImageOps.flip(img)
    if kind == "add_text":
        return add_text(img.convert("RGB"), op.get("text", ""), op.get("subtitle", ""), op.get("position", "auto"))
    raise ValueError(f"unknown edit '{kind}'")


EDIT_PLAN = """Turn this photo-edit request into a list of operations. Available operations (JSON objects):
{"op":"remove_background"} - transparent PNG cut-out
{"op":"replace_background","prompt":"new background scene"} - e.g. 'me in Tokyo' -> prompt 'a neon Tokyo street at night'
{"op":"blur_background"} - portrait-mode blur
{"op":"crop","format":"thumbnail|poster|square|story|wallpaper|banner"} or {"op":"crop","aspect":"16:9"}
{"op":"resize","scale":0.5}   {"op":"upscale"} (2x)
{"op":"adjust","brightness":1.2,"contrast":1.1,"saturation":1.3,"sharpness":1.5} (1.0 = unchanged; include only what's needed)
{"op":"filter","name":"grayscale|sepia|vintage|warm|cool|cinematic|cartoon|sketch|painting|vignette|blur"}
{"op":"rotate","degrees":90}   {"op":"flip","direction":"horizontal|vertical"}
{"op":"add_text","text":"...","subtitle":"","position":"auto|top|bottom|left"}
Request: "%s"
Return JSON: {"ops": [...], "note": "one short sentence describing the result"}. If something can't be done with
these, do the closest thing and say so in note."""


def _image_from(source: str | None) -> tuple[Image.Image, str]:
    s = (source or "last").strip().strip('"')
    if s.lower() in ("last", "it", "that", "the last one", "previous", ""):
        if _last["path"] and Path(_last["path"]).exists():
            return Image.open(_last["path"]), _last["path"]
        s = "clipboard"
    if s.lower() in ("clipboard", "copied", "paste"):
        from PIL import ImageGrab
        clip = ImageGrab.grabclipboard()
        if isinstance(clip, Image.Image):
            return clip, "clipboard"
        if isinstance(clip, list) and clip and Path(clip[0]).is_file():
            return Image.open(clip[0]), clip[0]
        raise ValueError("there's no image on the clipboard")
    if s.lower() in ("capture", "screen capture", "snip", "screenshot"):
        cap = config.ROOT / "data" / "last_capture.png"
        if cap.exists():
            return Image.open(cap), str(cap)
        from PIL import ImageGrab
        return ImageGrab.grab(), "screenshot"
    p = Path(os.path.expandvars(os.path.expanduser(s)))
    if p.is_file():
        return Image.open(p), str(p)
    from skills.files import search_roots, _walk
    words = [w for w in re.findall(r"\w+", s.lower()) if len(w) > 2]
    exts = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".heic"}
    best = None
    for root in search_roots():
        for f in _walk(root, 40000):
            if f.suffix.lower() in exts and all(w in f.name.lower() for w in words):
                if best is None or f.stat().st_mtime > best.stat().st_mtime:
                    best = f
    if best:
        return Image.open(best), str(best)
    raise ValueError(f"couldn't find an image matching '{s}'")


def _save(img: Image.Image, name: str, transparent: bool = False) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    safe = re.sub(r"[^\w\- ]", "", name)[:50].strip() or "image"
    p = OUT / f"{time.strftime('%Y-%m-%d %H%M%S')} {safe}.{'png' if transparent else 'jpg'}"
    if transparent:
        img.save(p)
    else:
        img.convert("RGB").save(p, quality=93)
    _last["path"] = str(p)
    return p


def _show(p: Path):
    try:
        os.startfile(p)
    except Exception:
        pass


# ---------------------------------------------------------------- tools
@tool("create_image",
      "Create an image with AI: YouTube thumbnails, posters, wallpapers, logos, social posts, art, illustrations, "
      "photos of anything. Optionally puts a title/subtitle on it (crisp text is added separately, so spelling is "
      "always right). Opens it when done.",
      {"description": {"type": "string", "description": "What the picture should show / its style"},
       "purpose": {"type": "string", "enum": list(SIZES), "description": "Sets the size/shape (default art)"},
       "title": {"type": "string", "description": "Text to put on it (thumbnails, posters)"},
       "subtitle": {"type": "string"}},
      ["description"])
def create_image(description: str, purpose: str = "art", title: str | None = None, subtitle: str | None = None):
    w, h = SIZES.get(purpose, SIZES["art"])
    events.progress("Creating it now, sir.")
    prompt = _enhance_prompt(description, purpose)
    gw, gh = (w, h) if max(w, h) <= 1600 else (int(w * 1600 / max(w, h)), int(h * 1600 / max(w, h)))
    img = _fit(_pollinations(prompt, gw, gh), (w, h))
    if title:
        img = add_text(img, title, subtitle or "", "auto")
    p = _save(img, title or description)
    _show(p)
    return f"Created and opened: {p}. (Prompt used: {prompt[:160]}) He can ask for changes, e.g. 'make it darker'."


@tool("edit_image",
      "Edit a photo or image by describing the change - remove/replace/blur the background ('put me on a beach', "
      "'make it look like I'm in Tokyo'), crop for a thumbnail/story, brighten, black & white, cartoon/sketch/painting "
      "style, add a title, upscale, rotate. Works on a file (name or path), 'clipboard', 'capture' (last screen snip) "
      "or 'last' (the last image made). Runs on the laptop - his photo isn't uploaded.",
      {"image": {"type": "string", "description": "File name/path, 'clipboard', 'capture' or 'last'"},
       "instruction": {"type": "string"}}, ["instruction"])
def edit_image(instruction: str, image: str = "last"):
    from skills.people import _llm_json
    img, src = _image_from(image)
    img = ImageOps.exif_transpose(img)
    if max(img.size) > 2400:
        img.thumbnail((2400, 2400))
    plan = _llm_json(EDIT_PLAN % instruction)
    ops = plan.get("ops") or []
    if not ops:
        return "I couldn't work out how to make that edit."
    events.progress("Editing it now." if not any(o.get("op") in ("replace_background",) for o in ops)
                    else "Cutting you out and painting a new background - about a minute.")
    for op in ops:
        img = _apply(img, op)
    transparent = img.mode == "RGBA" and any(o.get("op") == "remove_background" for o in ops)
    p = _save(img, f"edit {Path(src).stem if src not in ('clipboard', 'screenshot') else src}", transparent)
    _show(p)
    return f"Done: {plan.get('note', instruction)}. Saved and opened: {p}."


@tool("remove_background", "Cut the subject out of a photo (transparent PNG) - runs locally on the laptop.",
      {"image": {"type": "string", "description": "File name/path, 'clipboard', 'capture' or 'last'"}})
def remove_background(image: str = "last"):
    img, src = _image_from(image)
    events.progress("Cutting it out.")
    p = _save(cut_out(ImageOps.exif_transpose(img)), f"cutout {Path(src).stem}", transparent=True)
    _show(p)
    return f"Background removed: {p}"
