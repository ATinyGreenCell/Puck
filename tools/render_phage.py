"""Render the Puck phage mascot as animated GIFs, one per emotion name the puck can show.

    uv run --with cairosvg --with pillow python tools/render_phage.py      # from the repository's top

Writes firmware/main/boards/puck/phage_emoji/<emotion>.gif (on black, for the dark theme), and
red_<emotion>.gif for blackout mode: the same frames with brightness moved onto the red channel only, so no
green or blue subpixel ever lights. Geometry matches the Phage component on the design canvas. The firmware
(a fork of xiaozhi-esp32) is not included in this repository; without it the GIFs land in a new firmware/
folder (ignored by git) that nothing here reads. A contact sheet of the poses goes to tools/phage_poses.png.

Power: the puck decodes and pushes a frame to the panel only when a frame's own duration has passed. The
poses it shows for hours (neutral, sleepy, offline) therefore hold each frame for a long time (about one
frame a second or less); the ones for a few seconds of conversation stay lively.
"""

import io
import math
from pathlib import Path

import cairosvg
from PIL import Image

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "firmware/main/boards/puck/phage_emoji"
W, H = 160, 224          # pixels; viewBox is 200 x 280 (y from -30)
FRAMES = 16
FRAME_MS = 120

MINT, MINT_2, MINT_3, MINT_DARK, FACET = "#8DF2CF", "#7BE8C4", "#6EDDB8", "#4FC8A0", "#B8F9E4"
INK, CHEEK, SOFT = "#0E2A22", "#FF9EC0", "#CFE9E0"


def phage_svg(dy=0.0, leg_l=0.0, leg_r=0.0, eyes="open", eye_dy=0.0, eye_scale=1.0, blink=1.0,
              mouth="smile", talk=0.0, think=None, ears=0.0, zzz=None, dim=1.0, tear=None,
              brows=False, eye_dx=0.0, arrow=None, dots=None, ms=None) -> str:
    parts = []
    legs = f'fill="none" stroke="{MINT}" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"'
    parts.append(
        f'<g transform="rotate({leg_l} 86 200)" {legs}>'
        '<path d="M86 200 L58 212 L38 238"/><path d="M92 203 L74 222 L66 244"/>'
        f'<circle cx="38" cy="238" r="5" fill="{MINT}" stroke="none"/>'
        f'<circle cx="66" cy="244" r="5" fill="{MINT}" stroke="none"/></g>')
    parts.append(
        f'<g transform="rotate({leg_r} 114 200)" {legs}>'
        '<path d="M114 200 L142 212 L162 238"/><path d="M108 203 L126 222 L134 244"/>'
        f'<circle cx="162" cy="238" r="5" fill="{MINT}" stroke="none"/>'
        f'<circle cx="134" cy="244" r="5" fill="{MINT}" stroke="none"/></g>')
    parts.append(
        f'<rect x="76" y="192" width="48" height="11" rx="5.5" fill="{MINT_3}"/>'
        f'<rect x="88" y="136" width="24" height="58" rx="9" fill="{MINT_2}"/>'
        f'<path d="M92 148 H108 M92 160 H108 M92 172 H108 M92 184 H108" stroke="{MINT_DARK}" '
        'stroke-width="3" stroke-linecap="round"/>'
        f'<rect x="82" y="128" width="36" height="11" rx="5.5" fill="{MINT_3}"/>'
        f'<polygon points="100,14 148,40 148,100 100,126 52,100 52,40" fill="{MINT}" stroke="{MINT}" '
        'stroke-width="18" stroke-linejoin="round"/>'
        f'<polygon points="100,18 140,41 100,50 60,41" fill="{FACET}"/>')
    if ears > 0:
        parts.append(
            f'<g fill="none" stroke="{MINT}" stroke-width="4" stroke-linecap="round" opacity="{ears:.2f}">'
            '<path d="M30 58 Q21 72 30 86 M17 50 Q4 72 17 94"/>'
            '<path d="M170 58 Q179 72 170 86 M183 50 Q196 72 183 94"/></g>')
    ink = f'fill="none" stroke="{INK}" stroke-width="5" stroke-linecap="round"'
    if eyes == "open":
        rx, ry = 10 * eye_scale, 12 * eye_scale * blink
        parts.append(
            f'<g transform="translate({eye_dx} {eye_dy})">'
            f'<ellipse cx="82" cy="74" rx="{rx:.1f}" ry="{ry:.1f}" fill="{INK}"/>'
            f'<ellipse cx="118" cy="74" rx="{rx:.1f}" ry="{ry:.1f}" fill="{INK}"/>')
        if blink > 0.5:
            parts.append('<circle cx="85.5" cy="69" r="3.8" fill="#FFFFFF"/>'
                         '<circle cx="121.5" cy="69" r="3.8" fill="#FFFFFF"/>')
        parts.append('</g>')
    elif eyes == "happy":
        parts.append(f'<path d="M72 78 Q82 64 92 78 M108 78 Q118 64 128 78" {ink}/>')
    elif eyes == "closed":
        parts.append(f'<path d="M72 74 Q82 82 92 74 M108 74 Q118 82 128 74" {ink}/>')
    elif eyes == "sad":
        parts.append(f'<path d="M72 80 Q82 72 92 78 M108 78 Q118 72 128 80" {ink}/>')
    if brows:
        parts.append(f'<path d="M70 58 L91 65 M130 58 L109 65" {ink}/>')
    parts.append(f'<ellipse cx="66" cy="92" rx="8" ry="5" fill="{CHEEK}"/>'
                 f'<ellipse cx="134" cy="92" rx="8" ry="5" fill="{CHEEK}"/>')
    if mouth == "smile":
        parts.append(f'<path d="M92 94 Q100 102 108 94" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>')
    elif mouth == "o":
        parts.append(f'<ellipse cx="100" cy="97" rx="4.5" ry="5.5" fill="{INK}"/>')
    elif mouth == "talk":
        parts.append(f'<ellipse cx="100" cy="97" rx="7" ry="{max(1.2, talk):.1f}" fill="{INK}"/>')
    elif mouth == "grin":
        parts.append(f'<path d="M89 93 Q100 110 111 93 Z" fill="{INK}" stroke="{INK}" stroke-width="2" stroke-linejoin="round"/>')
    elif mouth == "flat":
        parts.append(f'<path d="M95 97 H105" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>')
    elif mouth == "frown":
        parts.append(f'<path d="M92 101 Q100 93 108 101" fill="none" stroke="{INK}" stroke-width="4" stroke-linecap="round"/>')
    if tear is not None:
        parts.append(f'<path d="M84 {86 + tear:.1f} q-4 7 0 9 q4 -2 0 -9z" fill="#7FC8FF"/>')
    if think:
        for (cx, cy, r), op in zip([(146, 8, 5), (160, -2, 7), (176, -14, 8)], think):
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{SOFT}" opacity="{op:.2f}"/>')
    body = "".join(parts)
    extra = ""
    if arrow is not None:   # updating: an arrow coming down into the head
        extra += (f'<g transform="translate(0 {arrow:.1f})" fill="none" stroke="{SOFT}" stroke-width="6" '
                  'stroke-linecap="round" stroke-linejoin="round">'
                  '<path d="M100 -24 V-2 M88 -14 L100 -2 L112 -14"/></g>')
    if dots is not None:    # searching: three dots, one lit at a time
        for k, x in enumerate((84, 100, 116)):
            extra += (f'<circle cx="{x}" cy="-14" r="5" fill="{SOFT}" '
                      f'opacity="{1.0 if k == dots else 0.25:.2f}"/>')
    if zzz:
        for (x, y, s), (rise, op) in zip([(140, 14, 1.0), (158, -6, 0.75)], zzz):
            z = f"M0 0 H12 L0 14 H12"
            extra += (f'<path d="{z}" transform="translate({x} {y - rise:.1f}) scale({s})" fill="none" '
                      f'stroke="#9DB0AA" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" '
                      f'opacity="{op:.2f}"/>')
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 -30 200 280" width="{W}" height="{H}">'
            f'<rect x="0" y="-30" width="200" height="280" fill="#000000"/>'
            f'<g transform="translate(0 {dy:.2f})" opacity="{dim:.2f}">{body}</g>{extra}</svg>')


def wave(t: float) -> float:
    return math.sin(2 * math.pi * t)


def pose_frames(pose: str) -> list[dict]:
    # The poses shown for hours: few frames, each held long ("ms"), so the puck decodes about one
    # frame a second or less. The body moves by 2 px at most: a whole-body move redraws everything.
    if pose == "neutral":       # idle and awake: a slow breath, an occasional blink (~1 frame/s)
        return [dict(ms=1500), dict(dy=-2, ms=1500), dict(ms=1500), dict(dy=-2, ms=1300),
                dict(dy=-2, blink=0.12, ms=90), dict(dy=-2, ms=200)]
    if pose == "sleepy":        # dimmed idle: the zzz drift up slowly (~1.3 frames/s)
        return [dict(eyes="closed", mouth="flat", dim=0.65, ms=750,
                     zzz=[(k * 7.5, 1 - k / 4), ((k * 7.5 + 15) % 30, 1 - ((k * 7.5 + 15) % 30) / 30)])
                for k in range(4)]
    if pose == "offline":       # can't reach its server: dim, eyes half shut, nearly still (~0.5/s)
        return [dict(eyes="sad", mouth="flat", dim=0.55, ms=2000),
                dict(dy=1.5, eyes="sad", mouth="flat", dim=0.55, ms=2000)]
    if pose == "searching":     # connecting, checking in, pairing: eyes scan, dots step (~6/s, brief)
        xs = [0, 4, 6, 4, 0, -4, -6, -4]
        return [dict(eye_dx=x, dots=k % 3, ms=160) for k, x in enumerate(xs)]
    if pose == "updating":      # installing: an arrow coming down into the head (~6/s, about a minute)
        return [dict(arrow=a, eye_dy=-3, mouth="o", ms=160) for a in (0, 4, 8, 12, 16, 20)]
    frames = []
    for i in range(FRAMES):
        t = i / FRAMES
        if pose == "listening":
            frames.append(dict(dy=-1.5 * wave(t), eye_scale=1.15, mouth="o", ears=0.35 + 0.65 * (0.5 + 0.5 * wave(2 * t))))
        elif pose == "thinking":
            tap = 8 if (i // 3) % 2 == 0 else 0
            think = [0.3 + 0.7 * max(0.0, wave(t - k / 6)) for k in range(3)]
            frames.append(dict(dy=-2 * wave(t), eye_dy=-5, leg_l=-tap, leg_r=8 - tap, think=think))
        elif pose == "talking":
            talk = [7, 3, 6, 2, 7, 5, 1.5, 6, 4, 7][i % 10]
            frames.append(dict(dy=-1.5 * wave(t), mouth="talk", talk=talk))
        elif pose == "happy":
            frames.append(dict(dy=-8 * abs(wave(t)), eyes="happy", mouth="grin",
                               leg_l=-6 * abs(wave(t)), leg_r=6 * abs(wave(t))))
        elif pose == "sad":
            frames.append(dict(dy=2 + 1.5 * wave(t / 1), eyes="sad", eye_dy=3, mouth="frown"))
        elif pose == "crying":
            frames.append(dict(dy=2 + 1.5 * wave(t), eyes="sad", eye_dy=3, mouth="frown", tear=14 * t))
        elif pose == "surprised":
            jump = -10 * max(0.0, wave(t)) if i < FRAMES // 2 else 0
            frames.append(dict(dy=jump, eye_scale=1.25, mouth="o", ears=0.6))
        elif pose == "angry":
            frames.append(dict(dy=1.5 * wave(2 * t), brows=True, mouth="flat"))
        else:
            raise ValueError(pose)
    return frames


# Every emotion name XiaoZhi uses, plus our own "listening" and "talking", mapped to a pose.
EMOTIONS = {
    "neutral": "neutral", "relaxed": "neutral", "confident": "neutral", "cool": "neutral",
    "happy": "happy", "laughing": "happy", "funny": "happy", "loving": "happy", "winking": "happy",
    "kissy": "happy", "delicious": "happy", "silly": "happy",
    "thinking": "thinking", "confused": "thinking",
    "sad": "sad", "embarrassed": "sad", "crying": "crying",
    "surprised": "surprised", "shocked": "surprised",
    "angry": "angry", "sleepy": "sleepy",
    "listening": "listening", "talking": "talking",
    # the puck's own states (boards/puck: the face follows its state, not just the conversation)
    "searching": "searching", "offline": "offline", "updating": "updating",
}


def to_red(im: Image.Image) -> Image.Image:
    """Blackout: brightness on the red channel only (green and blue stay dark), detail kept."""
    lum = im.convert("L")
    zero = Image.new("L", im.size, 0)
    return Image.merge("RGB", (lum, zero, zero))


def render(pose: str, red: bool = False) -> bytes:
    images, durations = [], []
    for params in pose_frames(pose):
        png = cairosvg.svg2png(bytestring=phage_svg(**params).encode(), output_width=W, output_height=H)
        im = Image.open(io.BytesIO(png)).convert("RGB")
        images.append(to_red(im) if red else im)
        durations.append(params.get("ms") or FRAME_MS)
    # One shared palette so colors don't flicker between frames.
    strip = Image.new("RGB", (W, H * len(images)))
    for k, im in enumerate(images):
        strip.paste(im, (0, k * H))
    palette = strip.quantize(colors=48, method=Image.Quantize.MEDIANCUT)
    frames = [im.quantize(palette=palette, dither=Image.Dither.NONE) for im in images]
    buf = io.BytesIO()
    frames[0].save(buf, format="GIF", save_all=True, append_images=frames[1:], duration=durations,
                   loop=0, optimize=False, disposal=1)
    return buf.getvalue()


def main() -> None:
    import json

    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.gif"):
        old.unlink()
    poses = sorted(set(EMOTIONS.values()))
    total = 0
    rendered = {}
    for pose in poses:
        rendered[pose] = render(pose)
        (OUT / f"{pose}.gif").write_bytes(rendered[pose])
        red = render(pose, red=True)
        (OUT / f"red_{pose}.gif").write_bytes(red)
        total += len(rendered[pose]) + len(red)
    # Other emotion names reuse a pose's file (see scripts/build_default_assets.py aliases support).
    aliases = {name: pose for name, pose in EMOTIONS.items() if name != pose}
    aliases.update({f"red_{name}": f"red_{pose}" for name, pose in EMOTIONS.items() if name != pose})
    (OUT / "aliases.json").write_text(json.dumps(aliases, indent=2) + "\n")
    sheet = Image.new("RGB", (W * len(poses), H))
    for k, pose in enumerate(poses):
        sheet.paste(Image.open(io.BytesIO(rendered[pose])).convert("RGB"), (k * W, 0))
    sheet.save(REPO / "tools" / "phage_poses.png")
    print(f"{len(poses)} poses x 2 palettes ({total / 1024:.0f} KiB) + {len(aliases)} aliases -> {OUT}")


if __name__ == "__main__":
    main()
