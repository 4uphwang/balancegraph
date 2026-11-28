"""docs/img/demo.gif 만들기: balancegraph demo 출력을 터미널처럼 한 줄씩 그린다.

uv run --with pillow python scripts/demo_gif.py t001 m003   (BG_QSET=v5, 로컬 Neo4j 필요, API 호출 없음)
"""

import sys

from PIL import Image, ImageDraw, ImageFont

from balancegraph import demo

FONT = ImageFont.truetype("/System/Library/Fonts/Menlo.ttc", 15)
CW, LH, PAD = 9, 21, 22
COLORS = {"prompt": "#7ee787", "head": "#f2cc60", "text": "#e6edf3", "code": "#79c0ff",
          "ok": "#7ee787", "bad": "#ff7b72", "dim": "#8b949e"}
BG, BAR = "#0d1117", "#161b22"


def frame(lines, rows):
    w = PAD * 2 + CW * demo.WIDTH
    h = PAD * 2 + 28 + LH * rows
    im = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(im)
    d.rectangle([0, 0, w, 28], fill=BAR)
    for i, c in enumerate(("#ff5f56", "#ffbd2e", "#27c93f")):
        d.ellipse([12 + i * 20, 8, 24 + i * 20, 20], fill=c)
    d.text((w // 2 - 60, 6), "balancegraph demo", font=FONT, fill=COLORS["dim"])
    for i, (kind, t) in enumerate(lines):
        d.text((PAD, 28 + PAD + i * LH), t, font=FONT, fill=COLORS[kind])
    return im


def main(qids):
    scripts = [demo.transcript(q) for q in qids]
    rows = max(len(s) for s in scripts)
    frames, durs = [], []
    for s in scripts:
        for i in range(1, len(s) + 1):
            kind = s[i - 1][0]
            frames.append(frame(s[:i], rows))
            durs.append(900 if kind == "prompt" else 650 if kind in ("head", "ok", "bad") else 160)
        durs[-1] = 3500
    frames[0].save("docs/img/demo.gif", save_all=True, append_images=frames[1:], duration=durs, loop=0, optimize=True)
    print("docs/img/demo.gif", len(frames), "frames")


if __name__ == "__main__":
    main(sys.argv[1:])
