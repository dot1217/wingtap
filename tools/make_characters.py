#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WingTap v2.0 마스코트 캐릭터 PNG 생성기.

`assets/characters/characters.json` 의 glyph·color·face 를 읽어
`assets/characters/<id>.png` (200x200 RGBA, 얼굴 없음 — 얼굴은 앱이 Canvas로 그려서 깜빡임·표정을 움직임)과
`assets/characters/_preview.png` (얼굴 포함 6종 미리보기)를 새로 그립니다.

  python tools/make_characters.py

모든 도형은 이 스크립트가 좌표로 직접 그린 창작 자산입니다(외부 이미지 없음).
새 캐릭터를 추가하려면 characters.json 에 항목을 넣고, 글자 모양은 아래 GLYPHS 에
같은 형식의 획 목록을 추가한 뒤 이 스크립트를 다시 실행하세요. (또는 PNG 파일만 직접 넣어도 됩니다.)
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFilter, ImageFont
except Exception as exc:  # pragma: no cover
    print("Pillow 가 필요해요: pip install Pillow  (" + str(exc) + ")")
    sys.exit(1)

ROOT = Path(__file__).resolve().parents[1]
CHARS_DIR = ROOT / "assets" / "characters"
META_PATH = CHARS_DIR / "characters.json"

SIZE = 200          # 최종 PNG 크기
SS = 4              # 슈퍼샘플링 배율 (부드러운 가장자리)
S = SIZE * SS

# 자모 글자 모양 — 200x200 좌표계의 둥근 획 목록.
# kind: "line" (둥근 끝·꺾임을 가진 선) / "ring" (중심선 반지름 r, 두께 w 의 고리)
GLYPHS = {
    "ㅊ": [
        {"kind": "line", "pts": [(100, 28), (100, 48)], "w": 24},
        {"kind": "line", "pts": [(48, 62), (152, 62)], "w": 26},
        {"kind": "line", "pts": [(100, 62), (24, 158)], "w": 26},
        {"kind": "line", "pts": [(100, 62), (176, 158)], "w": 26},
    ],
    "ㅇ": [
        {"kind": "ring", "c": (100, 100), "r": 52, "w": 44},
    ],
    "ㄱ": [
        {"kind": "line", "pts": [(44, 46), (154, 46), (154, 154)], "w": 28},
    ],
    "ㄴ": [
        {"kind": "line", "pts": [(46, 46), (46, 154), (156, 154)], "w": 28},
    ],
    "ㅎ": [
        {"kind": "line", "pts": [(100, 26), (100, 42)], "w": 22},
        {"kind": "line", "pts": [(70, 54), (130, 54)], "w": 22},
        {"kind": "ring", "c": (100, 120), "r": 31, "w": 26},
    ],
    "ㅋ": [
        {"kind": "line", "pts": [(44, 44), (154, 44), (154, 154)], "w": 26},
        {"kind": "line", "pts": [(102, 104), (154, 104)], "w": 24},
    ],
}


def rgba(h: str, a: int = 255):
    h = (h or "#000000").lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16), a)


def _sc(pts):
    return [(float(x) * SS, float(y) * SS) for x, y in pts]


def _round_line(draw: ImageDraw.ImageDraw, pts, width, fill):
    """둥근 끝·둥근 꺾임을 가진 두꺼운 선."""
    w = max(1, int(round(width * SS)))
    p = _sc(pts)
    if len(p) >= 2:
        draw.line(p, fill=fill, width=w, joint="curve")
    r = w / 2.0
    for (x, y) in p:
        draw.ellipse([x - r, y - r, x + r, y + r], fill=fill)


def _ring(draw: ImageDraw.ImageDraw, cx, cy, radius, width, fill):
    """(cx,cy) 중심 반지름 radius 의 중심선을 두께 width 로 두른 고리."""
    w = width * SS
    r_out = (radius + width / 2.0) * SS
    r_in = max(0.0, (radius - width / 2.0) * SS)
    cxs, cys = cx * SS, cy * SS
    draw.ellipse([cxs - r_out, cys - r_out, cxs + r_out, cys + r_out], fill=fill)
    if r_in > 0.5:
        draw.ellipse([cxs - r_in, cys - r_in, cxs + r_in, cys + r_in], fill=(0, 0, 0, 0))


def _draw_shape(img: Image.Image, spec, width_delta: int, fill):
    draw = ImageDraw.Draw(img)
    w = spec["w"] + width_delta
    if spec["kind"] == "line":
        _round_line(draw, spec["pts"], w, fill)
    elif spec["kind"] == "ring":
        _ring(draw, spec["c"][0], spec["c"][1], spec["r"], w, fill)


def render_body(char: dict) -> Image.Image:
    glyph = char.get("glyph") or "ㅇ"
    specs = GLYPHS.get(glyph, GLYPHS["ㅇ"])
    color = char.get("color", "#FF8FB8")
    deep = char.get("deep", "#C0567F")
    light = char.get("light", "#FFE0EC")

    # 1) 아래로 살짝 떨어진 은은한 그림자
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    sh = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    for spec in specs:
        _draw_shape(sh, spec, 22, (4, 10, 24, 80))
    sh = sh.filter(ImageFilter.GaussianBlur(9 * SS))
    img.alpha_composite(sh, (0, int(5 * SS)))

    # 2) 진한 외곽선 → 3) 본색
    for spec in specs:
        _draw_shape(img, spec, 14, rgba(deep))
    for spec in specs:
        _draw_shape(img, spec, 0, rgba(color))

    # 4) 하이라이트 층 (본체 안쪽에만 반투명으로 합성)
    hl = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    hd = ImageDraw.Draw(hl)
    for spec in specs:
        if spec["kind"] == "line":
            pts = spec["pts"]
            p = _sc(pts)
            w = max(2, int(round(spec["w"] * 0.22 * SS)))
            off = -spec["w"] * 0.22 * SS
            p2 = [(x + off * 0.6, y + off) for x, y in p]
            hd.line(p2, fill=rgba(light, 190), width=w, joint="curve")
            rr = w / 2.0
            for (x, y) in p2:
                hd.ellipse([x - rr, y - rr, x + rr, y + rr], fill=rgba(light, 190))
        else:
            cx, cy = spec["c"]
            rr = spec["r"] * SS
            th = max(2, int(spec["w"] * 0.26 * SS))
            off_r = (spec["r"] - spec["w"] * 0.24) * SS
            hd.arc([cx * SS - off_r, cy * SS - off_r, cx * SS + off_r, cy * SS + off_r],
                   start=195, end=265, fill=rgba(light, 200), width=th)
    # 본체가 있는 픽셀에만 하이라이트가 남도록 자름
    body_alpha = img.split()[3]
    hl_alpha = hl.split()[3]
    clipped = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    clipped.paste(hl, (0, 0), mask=Image.composite(hl_alpha, Image.new("L", (S, S), 0), body_alpha))
    img.alpha_composite(clipped)

    # 5) 작은 반짝이 점
    spot_map = {
        "ㅇ": [(60, 44, 8), (78, 32, 4)],
        "ㄱ": [(56, 30, 5), (72, 26, 3)],
        "ㄴ": [(30, 50, 5), (30, 70, 3)],
        "ㅎ": [(72, 104, 5), (62, 90, 3)],
        "ㅋ": [(56, 30, 5), (72, 26, 3)],
        "ㅊ": [(58, 48, 5), (46, 62, 3)],
    }
    d = ImageDraw.Draw(img)
    for sx, sy, sr in spot_map.get(glyph, []):
        d.ellipse([(sx - sr) * SS, (sy - sr) * SS, (sx + sr) * SS, (sy + sr) * SS],
                  fill=(255, 255, 255, 170))

    # 6) 고리(ㅇ·ㅎ) 안쪽 구멍은 그림자까지 깨끗이 비운다 (뒤 배경이 그대로 보이게)
    for spec in specs:
        if spec["kind"] == "ring":
            cx, cy = spec["c"]
            r_in = max(0.0, (spec["r"] - spec["w"] / 2.0)) * SS
            d.ellipse([cx * SS - r_in, cy * SS - r_in, cx * SS + r_in, cy * SS + r_in], fill=(0, 0, 0, 0))

    # 7) 얼굴 받침 — 옅은 색의 작은 얼굴 판. 어떤 배경 위에서도 눈·입이 또렷하게 보이게 한다.
    f = char.get("face") or {}
    el = f.get("eye_l", [0.42, 0.5]); er = f.get("eye_r", [0.58, 0.5]); mo = f.get("mouth", [0.5, 0.6])
    fx = (el[0] + er[0]) / 2.0 * SIZE
    ey = (el[1] + er[1]) / 2.0 * SIZE
    my = mo[1] * SIZE
    rad = float(f.get("eye_rad", 0.036)) * SIZE
    fcy = (ey + my) / 2.0
    rx = (abs(er[0] - el[0]) / 2.0 * SIZE) + rad * 1.45
    ry = (abs(my - ey) / 2.0) + rad * 1.75
    plate = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    pd = ImageDraw.Draw(plate)
    pd.ellipse([(fx - rx) * SS, (fcy - ry) * SS, (fx + rx) * SS, (fcy + ry) * SS], fill=rgba(light, 235))
    rings = [sp for sp in specs if sp["kind"] == "ring"]
    if rings:
        ring = rings[-1]
        rcx, rcy = ring["c"]
        r_hole = max(4.0, ring["r"] - ring["w"] / 2.0 - 1.5)
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).ellipse(
            [(rcx - r_hole) * SS, (rcy - r_hole) * SS, (rcx + r_hole) * SS, (rcy + r_hole) * SS], fill=255)
        pa = plate.split()[3]
        plate.putalpha(Image.composite(pa, Image.new("L", (S, S), 0), mask))
    img.alpha_composite(plate)

    return img.resize((SIZE, SIZE), Image.LANCZOS)


def draw_face(img: Image.Image, char: dict):
    """미리보기용 얼굴 (앱의 Canvas 얼굴과 같은 비율 좌표)."""
    face = char.get("face") or {}
    el = face.get("eye_l", [0.42, 0.5])
    er = face.get("eye_r", [0.58, 0.5])
    mo = face.get("mouth", [0.5, 0.6])
    rad = float(face.get("eye_rad", 0.036)) * SIZE
    d = ImageDraw.Draw(img)
    dark = (24, 32, 52, 255)
    for ex, ey in (el, er):
        x, y = ex * SIZE, ey * SIZE
        d.ellipse([x - rad, y - rad, x + rad, y + rad], fill=dark)
        # 작은 초승달 하이라이트
        d.ellipse([x - rad * 0.42, y - rad * 0.58, x + rad * 0.06, y - rad * 0.16], fill=(255, 255, 255, 235))
    mx, my = mo[0] * SIZE, mo[1] * SIZE
    mw, mh = rad * 1.75, rad * 1.25
    d.arc([mx - mw, my - mh, mx + mw, my + mh], start=20, end=160, fill=dark, width=max(3, int(rad * 0.52)))


def make_preview(cards):
    W, H = 6 * 170, 208
    sheet = Image.new("RGBA", (W, H), (12, 20, 36, 255))
    d = ImageDraw.Draw(sheet)
    try:
        font = ImageFont.truetype("/usr/share/fonts/pickle-hwp/NotoSansCJKkr-Regular.ttf", 16)
    except Exception:
        font = ImageFont.load_default()
    for i, (char, card) in enumerate(cards):
        x = i * 170 + (170 - 124) // 2
        card2 = card.copy()
        draw_face(card2, char)
        sheet.alpha_composite(card2.resize((124, 124), Image.LANCZOS), (x, 22))
        label = f"{char.get('name', char.get('id'))} · {char.get('glyph', '')}"
        tw = d.textlength(label, font=font) if hasattr(d, "textlength") else 60
        d.text((i * 170 + (170 - tw) / 2, 160), label, fill=(226, 232, 240, 255), font=font)
    return sheet


def main() -> int:
    meta = json.loads(META_PATH.read_text(encoding="utf-8"))
    chars = meta.get("characters") or []
    preview_cards = []
    for char in chars:
        img = render_body(char)
        out = CHARS_DIR / (char.get("image") or f"{char['id']}.png")
        img.save(out)
        preview_cards.append((char, img.copy()))
        print(f"✓ {out.relative_to(ROOT)}  ({SIZE}x{SIZE}, glyph={char.get('glyph')}, color={char.get('color')})")
    if preview_cards:
        p = make_preview(preview_cards)
        p.save(CHARS_DIR / "_preview.png")
        print(f"✓ {(CHARS_DIR / '_preview.png').relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
