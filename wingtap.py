#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WingTap (윙탭) - 무료 AI 컴퓨터 조종사
=============================================================
화면을 보고, 동그라미·말풍선으로 어디를 누를지 알려 주고, 실제로 마우스·키보드를
움직여 주는 데스크톱 앱이에요. 비용은 0원!

두 가지 모드:
  (1) AI 모드        - 무료 API 키만 있으면 화면을 캡처(mss) → AI Vision에 질문 → 0~1000 좌표/동작(JSON) 수신
                        → pyautogui로 실제 클릭·입력·단축키·스크롤 실행.
                        API 키가 gsk_… → Groq(qwen/qwen3.8-27b 비전, openai/gpt-oss-120b 텍스트), sk-or-… → OpenRouter,
                        sk-… → OpenAI(gpt-4o-mini), AIza… / AQ.… → Gemini를 자동으로 사용해요.
  (2) 매크로(오프라인) 모드 - API 키 없이도 앱 실행·웹 검색·볼륨·스크린샷·타이핑·창 전환 등.

안전장치:
  * pyautogui.FAILSAFE = True (마우스를 화면 모서리로 몰면 즉시 정지)
  * Esc 키 3번 연타 (Windows 전역 감지 / macOS는 pynput 있으면 감지) 또는 '■ 중지' 버튼으로 즉시 중단
  * 결제·삭제·전송 등 민감한 동작 전 3초 카운트다운 (확인 모드 켜면 모든 동작 전 카운트다운)

실행:  python wingtap.py   (또는 윈도우에서 run_windows.bat 더블클릭)
"""

from __future__ import annotations

import base64
import io
import json
import math
import os
import random
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

IS_WIN = sys.platform.startswith("win")
IS_MAC = sys.platform == "darwin"

# Windows 고해상도(DPI)에서도 마우스 좌표가 화면 픽셀과 맞도록 pyautogui보다 먼저 설정
if IS_WIN:
    try:
        import ctypes

        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PER_MONITOR_AWARE_V2
        except Exception:
            ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

APP_NAME = "WingTap"
APP_DIR = Path.home() / ".wingtap"
CONFIG_PATH = APP_DIR / "config.json"
DEFAULT_MODEL = "gemini-3.8-flash"
# 2026년 12월 Google AI Studio 현역 안정(Stable) 모델 — 404(종료)면 이 순서로 자동 폴백
GEMINI_FALLBACK_MODELS = ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"]
MODEL_CHOICES = list(GEMINI_FALLBACK_MODELS)
# 2026-12-01 종료된 gemini-2.5-flash 등 구세대 모델 — config.json 로드 시 자동 마이그레이션
RETIRED_GEMINI_MODELS = {
    "gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.5-pro",
    "gemini-2.0-flash", "gemini-2.0-flash-lite",
    "gemini-1.5-flash", "gemini-1.5-flash-8b", "gemini-1.5-pro",
}

# OpenAI 호환 Chat Completions API를 쓰는 엔진들 — 키 접두사로 자동 선택
# Groq (무료 키가 gsk_... 로 시작)
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_VISION_MODEL = "qwen/qwen3.8-27b"
GROQ_TEXT_MODEL = "openai/gpt-oss-120b"
GROQ_TEXT_FALLBACK_MODELS = ["llama-3.3-70b-versatile"]

# OpenRouter (sk-or-... 로 시작) — 비전·텍스트 모두 Gemini Flash, 무료 모델로 폴백
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_VISION_MODELS = [
    "google/gemini-2.5-flash",
    "qwen/qwen3-vl-8b-instruct:free",
    "openai/gpt-4o-mini",
]
OPENROUTER_TEXT_MODELS = [
    "google/gemini-2.5-flash",
    "openai/gpt-4o-mini",
    "qwen/qwen3-vl-8b-instruct:free",
]

# OpenAI (sk-... 로 시작, sk-or-·sk-ant- 제외)
OPENAI_API_URL = "https://api.openai.com/v1/chat/completions"
OPENAI_VISION_MODEL = "gpt-4o-mini"
OPENAI_TEXT_MODEL = "gpt-4o-mini"
OPENAI_TEXT_FALLBACK_MODELS = ["gpt-4.1-mini"]

# 색상 팔레트
BG = "#0b1220"
PANEL = "#111c31"
PANEL2 = "#1b2a45"
FG = "#e2e8f0"
MUTED = "#8aa0bd"
GREEN = "#22c55e"
SKY = "#38bdf8"
DANGER = "#ef4444"
AMBER = "#f59e0b"

# v2.0 "Skydive" 다크 글래스 팔레트 — 작은 떠 있는 오버레이 UI 용
GLASS = "#0C1424"
GLASS_HI = "#131F35"
GLASS_INPUT = "#101B2F"
GLASS_BORDER = "#24354F"
GLASS_DIM = "#1B2B47"
TEXT = "#EAF1FB"
TEXT_DIM = "#93A6C2"
TEXT_FAINT = "#61748F"
SOFT_SKY = "#7DD3FC"
SOFT_GREEN = "#6EE7B7"
SOFT_AMBER = "#FCD34D"
SOFT_ROSE = "#FDA4AF"

# ---------------------------------------------------------------------------
# 선택적 의존성
# ---------------------------------------------------------------------------
try:
    import tkinter as tk
    from tkinter import messagebox
    from tkinter import ttk
except Exception:  # pragma: no cover
    tk = None
    messagebox = None
    ttk = None

try:
    import pyautogui

    pyautogui.FAILSAFE = True
    pyautogui.PAUSE = 0.05
except Exception:  # pragma: no cover
    pyautogui = None

try:
    import mss
except Exception:  # pragma: no cover
    mss = None

try:
    from PIL import Image
except Exception:  # pragma: no cover
    Image = None

try:
    import speech_recognition as sr
except Exception:  # pragma: no cover
    sr = None


# ---------------------------------------------------------------------------
# 설정 / 유틸
# ---------------------------------------------------------------------------
def is_retired_model(model) -> bool:
    """종료된 구모델(gemini-2.5-flash·gemini-2.0-flash 등)인지 판단한다."""
    m = str(model or "").strip().lower()
    if not m:
        return True
    if m in MODEL_CHOICES:
        return False
    if m in RETIRED_GEMINI_MODELS:
        return True
    # gemini-1.x / gemini-2.x 처럼 구세대 번호면 종료된 모델로 본다.
    return bool(re.match(r"^gemini-[12](?:[.\-]|$)", m))


def migrate_config_model(cfg: dict) -> bool:
    """설정에 구모델이 저장돼 있으면 최신 기본 모델(gemini-3.8-flash)로 바꾼다."""
    if not isinstance(cfg, dict):
        return False
    if "model" in cfg and is_retired_model(cfg.get("model")):
        cfg["model"] = DEFAULT_MODEL
        return True
    return False


def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        data = data if isinstance(data, dict) else {}
    except Exception:
        return {}
    if migrate_config_model(data):
        save_config(data)  # 구모델 → gemini-3.8-flash 자동 마이그레이션 저장
    return data


def save_config(cfg: dict) -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            os.chmod(CONFIG_PATH, 0o600)
        except Exception:
            pass
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 로그 · 다정한 한국어 오류 안내 (v2.0)
#   실제 원인은 ~/.wingtap/wingtap.log 에 남기고, 화면에는 짧은 한국어 한 줄만 띄운다.
# ---------------------------------------------------------------------------
LOG_PATH = APP_DIR / "wingtap.log"

FRIENDLY_MESSAGES = {
    "no_key": "AI 키가 아직 없어요 — 설정에서 키를 넣어 주세요",
    "auth": "키가 만료됐거나 잘못됐어요 — 설정에서 다시 넣어 주세요",
    "quota": "무료 한도를 잠깐 넘었어요 — 1분 뒤에 다시 해 볼까요?",
    "credit": "크레딧이 부족해요 — 다른 모델이나 키로 바꿔 볼까요?",
    "model": "AI 모델을 찾지 못했어요 — 설정에서 모델을 바꿔 주세요",
    "network": "인터넷에 연결하지 못했어요 — 연결을 확인해 주세요",
    "parse": "AI 답을 알아듣기 어려웠어요 — 한 번 더 해 볼까요?",
    "empty": "AI가 빈 답을 보냈어요 — 한 번 더 해 볼까요?",
    "server": "AI 서버가 잠깐 삐걱거려요 — 조금 뒤에 다시 해 볼까요?",
    "failsafe": "비상정지! 마우스를 화면 모서리로 옮겨서 멈췄어요",
    "max_steps": "8단계까지 했는데 아직 안 끝났어요 — 더 쉽게 말해 줄까요?",
    "unknown": "아직 이 명령은 몰라요 — 다른 말로 해 볼까요?",
    "mic": "마이크를 쓸 수 없어요 — 글로 입력해도 똑같이 돼요",
    "mic_fail": "잘 못 들었어요 — 다시 한 번 말해 줄래요?",
    "stopped": "멈췄어요. 다시 말해 주면 이어서 할게요.",
    "default": "잠깐 문제가 생겼어요 — 다시 해 볼까요?",
}


def log_event(kind: str, message: str) -> None:
    """실제 원인을 ~/.wingtap/wingtap.log 에 남긴다 (절대 예외를 내지 않는다)."""
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_PATH.open("a", encoding="utf-8") as fp:
            fp.write(f"[{stamp}] [{kind}] {str(message).rstrip()}\n")
        try:
            if LOG_PATH.stat().st_size > 512 * 1024:
                tail = LOG_PATH.read_text(encoding="utf-8", errors="replace")[-200_000:]
                LOG_PATH.write_text(tail, encoding="utf-8")
        except Exception:
            pass
    except Exception:
        pass


def log_exception(context: str, exc) -> None:
    """예외의 전체 traceback·HTTP 상세를 로그에만 기록한다."""
    try:
        if isinstance(exc, BaseException):
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        else:
            detail = str(exc)
    except Exception:
        detail = str(exc)
    log_event("error", f"{context}: {detail}")


def classify_error(err) -> str:
    """예외/문자열을 화면에 보여 줄 안내 종류로 바꾼다."""
    if isinstance(err, str) and err in FRIENDLY_MESSAGES:
        return err
    text = str(err or "").lower()
    if any(k in text for k in ("402", "credit", "크레딧", "payment required", "insufficient")):
        return "credit"
    if any(k in text for k in ("429", "한도", "rate limit", "quota", "too many requests")):
        return "quota"
    if any(k in text for k in ("404", "모델", "model_not_found", "not found", "does not exist", "not supported", "decommissioned", "no longer")):
        return "model"
    if any(k in text for k in ("401", "403", "api key", "api 키", "unauthorized", "unauthenticated", "access_token_type", "권한")):
        return "auth"
    if any(k in text for k in ("urlerror", "인터넷", "연결", "timed out", "timeout", "getaddrinfo", "connection", "network", "name or service")):
        return "network"
    if any(k in text for k in ("json", "읽지 못", "형식이 예상", "알아듣")):
        return "parse"
    if any(k in text for k in ("빈 답", "finish_reason", "finishreason", "empty")):
        return "empty"
    if any(k in text for k in ("키가 없", "키가 필요", "no_key")):
        return "no_key"
    if any(k in text for k in ("500", "502", "503", "서버 오류")):
        return "server"
    return "default"


def friendly_error(err) -> str:
    """화면·말풍선에는 항상 짧고 다정한 한국어 한 줄만 (영문 코드·HTTP 상세 숨김)."""
    return FRIENDLY_MESSAGES[classify_error(err)]


# ---------------------------------------------------------------------------
# 마스코트 캐릭터 (v2.0) — assets/characters/characters.json + PNG
#   코드를 고치지 않고 JSON 항목과 PNG만 추가하면 캐릭터가 늘어난다.
#   각 캐릭터의 persona(말투·성격·반응 문구)가 말풍선·시작/완료/오류 안내·잔말에 쓰인다.
# ---------------------------------------------------------------------------
ASSET_DIR = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent)) / "assets"
CHARACTERS_DIR = ASSET_DIR / "characters"
CHARACTERS_JSON = CHARACTERS_DIR / "characters.json"
CHARACTER_MOODS = ("greeting", "listening", "ack", "thinking", "working", "done", "error")
DEFAULT_CHARACTER_ID = "cheese"

# 자모 글자 모양 획 (200x200 좌표계) — tools/make_characters.py 와 같은 도형.
# Tk 창에서는 이 획을 Canvas 벡터로 직접 그려 어떤 배경·배율에서도 가장자리가 깨끗하다.
GLYPH_STROKES = {
    "ㅊ": [
        {"kind": "line", "pts": [(100, 28), (100, 48)], "w": 24},
        {"kind": "line", "pts": [(48, 62), (152, 62)], "w": 26},
        {"kind": "line", "pts": [(100, 62), (24, 158)], "w": 26},
        {"kind": "line", "pts": [(100, 62), (176, 158)], "w": 26},
    ],
    "ㅇ": [{"kind": "ring", "c": (100, 100), "r": 52, "w": 44}],
    "ㄱ": [{"kind": "line", "pts": [(44, 46), (154, 46), (154, 154)], "w": 28}],
    "ㄴ": [{"kind": "line", "pts": [(46, 46), (46, 154), (156, 154)], "w": 28}],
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
GLYPH_SPOTS = {
    "ㅇ": [(60, 44, 8), (78, 32, 4)],
    "ㄱ": [(56, 30, 5), (72, 26, 3)],
    "ㄴ": [(30, 50, 5), (30, 70, 3)],
    "ㅎ": [(72, 104, 5), (62, 90, 3)],
    "ㅋ": [(56, 30, 5), (72, 26, 3)],
    "ㅊ": [(58, 48, 5), (46, 62, 3)],
}

_FALLBACK_CHARACTER = {
    "id": "cheese", "name": "치즈", "glyph": "ㅊ", "color": "#FF8FB8", "deep": "#D95C8C", "light": "#FFD0E2",
    "image": "cheese.png",
    "face": {"eye_l": [0.43, 0.58], "eye_r": [0.57, 0.58], "mouth": [0.5, 0.665], "eye_rad": 0.038},
    "persona": {
        "tone": "밝고 당차고 능동적 · 반말 · 가끔 농담", "style": "반말",
        "lines": {
            "greeting": ["뭐 도와줄까? 바로 해 줄게!"],
            "listening": ["응, 듣고 있어! 말해 봐!"],
            "ack": ["오케이, 바로 간다!"],
            "thinking": ["음… 잠깐만 생각해 볼게"],
            "working": ["지금 하는 중이야, 조금만 기다려!"],
            "done": ["짠! 다 했어 ㅋㅋ"],
            "error": ["이건 좀 막혔어… 다시 해 볼까?"],
        },
        "bubbles": {
            "default": "바로 해 줄게!", "click": "여기 눌러 볼게!", "type": "여기에 써 볼게!",
            "scroll": "화면 굴려 볼게!", "wait": "잠깐만 기다려!",
        },
    },
}


def _norm_character(raw) -> dict | None:
    if not isinstance(raw, dict):
        return None
    cid = str(raw.get("id") or "").strip()
    if not cid:
        return None
    persona = raw.get("persona") if isinstance(raw.get("persona"), dict) else {}
    fb = _FALLBACK_CHARACTER["persona"]
    lines = {}
    for k in CHARACTER_MOODS:
        v = persona.get(k)
        vals = [str(x).strip() for x in (v if isinstance(v, list) else [v]) if str(x or "").strip()]
        lines[k] = vals or list(fb["lines"][k])
    bubbles = {}
    b = persona.get("bubbles") if isinstance(persona.get("bubbles"), dict) else {}
    for k, v in b.items():
        if str(v or "").strip():
            bubbles[str(k)] = str(v).strip()
    if "default" not in bubbles:
        bubbles["default"] = lines["ack"][0]
    face = dict(_FALLBACK_CHARACTER["face"])
    face_raw = raw.get("face") if isinstance(raw.get("face"), dict) else {}
    for k in ("eye_l", "eye_r", "mouth"):
        v = face_raw.get(k)
        if isinstance(v, (list, tuple)) and len(v) == 2:
            try:
                face[k] = [float(v[0]), float(v[1])]
            except Exception:
                pass
    try:
        face["eye_rad"] = max(0.012, min(0.08, float(face_raw.get("eye_rad", face["eye_rad"]))))
    except Exception:
        pass
    out = dict(raw)
    out.update({
        "id": cid,
        "name": str(raw.get("name") or cid).strip(),
        "glyph": str(raw.get("glyph") or "ㅇ").strip(),
        "color": str(raw.get("color") or "#FF8FB8").strip(),
        "deep": str(raw.get("deep") or raw.get("color") or "#C0567F").strip(),
        "light": str(raw.get("light") or "#FFE0EC").strip(),
        "image": str(raw.get("image") or f"{cid}.png").strip(),
        "face": face,
        "persona": {
            "tone": str(persona.get("tone") or "").strip(),
            "style": str(persona.get("style") or "반말").strip(),
            "lines": lines,
            "bubbles": bubbles,
        },
    })
    return out


def load_characters(path=None) -> list[dict]:
    """assets/characters/characters.json 에서 캐릭터 목록을 읽는다.
    파일이 없거나 망가져도 기본 캐릭터 하나로 앱이 계속 동작한다."""
    p = Path(path) if path else CHARACTERS_JSON
    chars = []
    try:
        meta = json.loads(p.read_text(encoding="utf-8"))
        raw_list = meta.get("characters") if isinstance(meta, dict) else meta
        for raw in raw_list or []:
            c = _norm_character(raw)
            if c:
                chars.append(c)
    except Exception:
        chars = []
    return chars or [dict(_FALLBACK_CHARACTER)]


def character_map(chars=None) -> dict:
    return {c["id"]: c for c in (chars if chars is not None else load_characters())}


def default_character_id(chars=None, path=None) -> str:
    cs = chars if chars is not None else load_characters(path)
    want = ""
    try:
        meta = json.loads(Path(path).read_text(encoding="utf-8")) if path else json.loads(CHARACTERS_JSON.read_text(encoding="utf-8"))
        if isinstance(meta, dict):
            want = str(meta.get("default") or "").strip()
    except Exception:
        want = ""
    ids = {c["id"] for c in cs}
    if want in ids:
        return want
    if DEFAULT_CHARACTER_ID in ids:
        return DEFAULT_CHARACTER_ID
    return cs[0]["id"]


def get_character(cid=None, chars=None) -> dict:
    cs = chars if chars is not None else load_characters()
    m = character_map(cs)
    cid = str(cid or "").strip()
    if cid in m:
        return m[cid]
    did = default_character_id(cs)
    return m.get(did, cs[0])


def normalize_character_id(cid, chars=None) -> str:
    return get_character(cid, chars)["id"]


def apply_character_to_config(cfg: dict, cid, chars=None) -> dict:
    """설정(config.json)에 캐릭터 선택을 저장 가능한 id로 정규화해 둔다."""
    if not isinstance(cfg, dict):
        return cfg
    cfg["character"] = get_character(cid, chars)["id"]
    return cfg


def persona_line(char: dict, kind: str, rng=None, **fmt) -> str:
    """캐릭터 성향(persona)에서 상황에 맞는 한 줄을 고른다 (LLM 없이 고정 문구 목록)."""
    persona = (char or {}).get("persona") or {}
    lines = persona.get("lines") or {}
    pool = lines.get(kind) or persona.get(kind) or []
    if not pool:
        pool = _FALLBACK_CHARACTER["persona"]["lines"].get(kind) or ["해 볼게!"]
    idx = 0
    if rng is not None:
        try:
            idx = int(rng.randrange(len(pool)))
        except Exception:
            idx = 0
    line = str(pool[idx % len(pool)])
    if fmt:
        try:
            line = line.format(**fmt)
        except Exception:
            pass
    return line


def persona_bubble(char: dict, action: str = "default", rng=None) -> str:
    """AI가 말풍선 문장을 비워 보냈을 때 쓸, 캐릭터 성향의 짧은 동작 문구."""
    persona = (char or {}).get("persona") or {}
    bubbles = persona.get("bubbles") or {}
    act = str(action or "default").strip().lower()
    line = bubbles.get(act) or bubbles.get("default")
    if not line:
        line = persona_line(char, "ack", rng)
    return str(line)


# ---------------------------------------------------------------------------
# 로컬 기억 (~/.wingtap/memory.json) — 성공한 명령 · 사용자 별칭
# ---------------------------------------------------------------------------
MEMORY_PATH = APP_DIR / "memory.json"
MAX_AI_STEPS = 8
DEFAULT_CFG = {
    "mode": "auto",
    "gemini_api_key": "",
    "model": DEFAULT_MODEL,
    "confirm_mode": False,
    "cursor_color": "#38bdf8",
    "cursor_speed": 1.0,
    "auto_minimize": False,
    "mini_pos": "bottom",
    # v2.0
    "engine_override": "auto",   # auto | Gemini | Groq | OpenRouter | OpenAI
    "character": "cheese",       # assets/characters/characters.json 의 id
    "mascot_visible": True,
    "mascot_pos": None,          # [x, y]
    "window_pos": None,          # [x, bottom_y]
}


def load_memory() -> dict:
    try:
        data = json.loads(MEMORY_PATH.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except Exception:
        data = {}
    if not isinstance(data.get("aliases"), dict):
        data["aliases"] = {}
    if not isinstance(data.get("successes"), list):
        data["successes"] = []
    return data


def save_memory(mem: dict) -> None:
    try:
        APP_DIR.mkdir(parents=True, exist_ok=True)
        MEMORY_PATH.write_text(json.dumps(mem, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def norm_command(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower()).strip(" .!?~")


def remember_success(mem: dict, command: str, mode: str = "macro") -> dict:
    """성공한 명령을 memory.json에 기록(count 증가). 같은 명령은 하나로 합친다."""
    key = norm_command(command)
    if not key:
        return mem
    now = datetime.now().isoformat(timespec="microseconds")
    rows = mem.setdefault("successes", [])
    if not isinstance(rows, list):
        rows = []
        mem["successes"] = rows
    for row in rows:
        if isinstance(row, dict) and norm_command(str(row.get("command", ""))) == key:
            row["count"] = int(row.get("count", 1)) + 1
            row["last"] = now
            row["mode"] = mode
            break
    else:
        rows.append({"command": command.strip(), "count": 1, "last": now, "mode": mode})
    rows.sort(key=lambda r: str(r.get("last", "")) if isinstance(r, dict) else "", reverse=True)
    mem["successes"] = rows[:60]
    return mem


def recent_successes(mem: dict, n: int = 5) -> list:
    rows = [r for r in mem.get("successes", []) if isinstance(r, dict) and str(r.get("command", "")).strip()]
    rows.sort(key=lambda r: str(r.get("last", "")), reverse=True)
    return rows[:n]


def memory_prompt_hint(mem: dict) -> str:
    rows = recent_successes(mem, 5)
    aliases = mem.get("aliases", {}) or {}
    parts = []
    if rows:
        parts.append("최근에 성공했던 명령(참고): " + ", ".join(f'"{r["command"]}"' for r in rows))
    if aliases:
        parts.append("사용자 별칭: " + ", ".join(f'"{k}"→{v}' for k, v in list(aliases.items())[:8]))
    return "\n".join(parts)


def resolve_alias(mem: dict, goal: str):
    """목표가 별칭 이름과 같거나 별칭 이름을 포함하면 별칭의 실제 값(URL/명령)을 돌려준다."""
    aliases = mem.get("aliases", {}) or {}
    key = norm_command(goal)
    for name, value in aliases.items():
        if norm_command(name) == key:
            return str(value)
    for name, value in aliases.items():
        if len(name) >= 2 and norm_command(name) in key:
            return str(value)
    return None


# ---------------------------------------------------------------------------
# 복합(연속) 명령 문장 분리 — 오프라인 모드
# ---------------------------------------------------------------------------
_COMPOUND_SPLIT = re.compile(
    r"\s*(?:,|그리고|그다음(?:에)?|다음\s*에|이어서|한\s*다음(?:에)?|한\s*뒤(?:에)?|후에|그\s*후(?:에)?)\s*"
)
_COMPOUND_VERB = re.compile(r"(?:들어가|검색하|입력하|실행하|열|틀|켜|눌러|찾아|가|보|하)(?:서|고)(?=\s)")


def split_compound(goal: str) -> list:
    """'유튜브 켜서 검색하고 영상 틀어줘' 같은 복합 명령을 순서대로 나눈다."""
    t = (goal or "").strip().rstrip(".!?~")
    if not t:
        return []
    marked = _COMPOUND_SPLIT.sub("‖", t)
    marked = _COMPOUND_VERB.sub(lambda m: m.group(0) + "‖", marked)
    parts = [p.strip(" ,") for p in marked.split("‖")]
    parts = [p for p in parts if p]
    return parts[:8] if parts else [t]


def kfont(size: int, bold: bool = True):
    fam = "Malgun Gothic" if IS_WIN else ("Apple SD Gothic Neo" if IS_MAC else "Noto Sans CJK KR")
    return (fam, size, "bold" if bold else "normal")


def norm_to_screen(nx, ny, sw: int, sh: int):
    """0~1000 정규화 좌표 → 실제 화면 픽셀 좌표."""
    x = int(round(float(nx) * sw / 1000.0))
    y = int(round(float(ny) * sh / 1000.0))
    return max(0, min(sw - 1, x)), max(0, min(sh - 1, y))


def normalize_hotkey(raw):
    """['ctrl','c'] / 'ctrl+c' 형태를 pyautogui용 키 목록으로 정리."""
    if isinstance(raw, str):
        parts = re.split(r"[+\s,]+", raw.strip().lower())
    else:
        parts = [str(p).strip().lower() for p in (raw or [])]
    alias = {
        "control": "ctrl", "ctl": "ctrl", "ctrl": "ctrl",
        "cmd": "command" if IS_MAC else "win",
        "command": "command" if IS_MAC else "win",
        "meta": "command" if IS_MAC else "win",
        "super": "command" if IS_MAC else "win",
        "win": "command" if IS_MAC else "win",
        "windows": "command" if IS_MAC else "win",
        "option": "alt", "opt": "alt", "alt": "alt",
        "shift": "shift",
        "enter": "enter", "return": "enter", "tab": "tab",
        "esc": "esc", "escape": "esc", "space": "space",
        "backspace": "backspace", "delete": "delete", "del": "delete",
        "up": "up", "down": "down", "left": "left", "right": "right",
    }
    keys = [alias.get(p, p) for p in parts if p]
    if IS_MAC:
        keys = ["command" if k == "ctrl" else k for k in keys]
    return keys


def capture_screen(max_w: int = 1280):
    """주 모니터 캡처 → (PNG bytes, 원본 가로, 원본 세로). Gemini 입력용으로 축소."""
    with mss.mss() as sct:
        mon = sct.monitors[1]
        shot = sct.grab(mon)
        full_w, full_h = shot.size
        img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
        if max_w and full_w > max_w:
            ratio = max_w / float(full_w)
            img = img.resize((max_w, max(1, int(full_h * ratio))), Image.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue(), full_w, full_h


def is_sensitive_text(text: str) -> bool:
    words = [
        "결제", "구매", "주문", "송금", "이체", "입금", "삭제", "제거", "포맷",
        "비밀번호", "비번", "로그인", "로그아웃", "전송", "보내", "제출", "업로드",
        "공개", "초기화", "종료", "닫기", "탈퇴", "구독", "환불", "신고", "차단",
        "pay", "buy", "purchase", "delete", "remove", "send", "submit", "password",
    ]
    low = (text or "").lower()
    return any(w in low for w in words)


# ---------------------------------------------------------------------------
# Gemini Vision REST API 호출 (표준 라이브러리만 사용)
# ---------------------------------------------------------------------------
def build_prompt(goal: str, history: list, step: int, max_steps: int, sw: int, sh: int, memory_hint: str = "") -> str:
    hist_lines = "\n".join(f"  - {h}" for h in history[-10:]) or "  (아직 없음)"
    os_name = "Windows" if IS_WIN else ("macOS" if IS_MAC else sys.platform)
    hint_block = f"\n참고 정보(로컬 기억):\n{memory_hint}\n" if memory_hint else ""
    return f"""너는 지금 사용자의 컴퓨터 화면을 보고 마우스와 키보드를 직접 조작하는 AI 비서 '{APP_NAME}'다.
운영체제: {os_name}
화면 해상도: 가로 {sw}px, 세로 {sh}px
원래 목표(전체 명령): {goal}
현재 단계: {step} / {max_steps}
지금까지 한 일:
{hist_lines}
{hint_block}
규칙:
1. 첨부된 스크린샷은 방금 찍은 화면이다. 그 화면을 보고 '이번 단계에서 할 딱 하나의 동작'을 골라라. 좌표는 반드시 0~1000 정규화 좌표로 답하라. x=0은 화면 왼쪽 끝, x=1000은 오른쪽 끝, y=0은 맨 위, y=1000은 맨 아래다.
2. 클릭할 때는 대상(버튼·아이콘·글자)의 한가운데를 정확히 찍어라. 화면에 보이지 않는 것은 누르지 마라.
3. 글자를 입력하기 전에는 반드시 입력창을 먼저 클릭해야 한다. 클릭은 click, 다음 스텝에서 type을 따로 사용하라. 한 스텝에 한 동작만.
4. type은 지금 커서가 입력창 안에 있을 때만 사용하라. 한글도 그대로 text에 적으면 된다. 줄바꿈은 \\n.
5. 단축키는 hotkey로 keys 배열에 적는다. 예: 복사 ["ctrl","c"], 주소창 ["ctrl","l"], 맥이면 ["command","l"].
6. scroll은 amount에 1~10(위로) 또는 -1~-10(아래로) 정수를 넣어라. wait는 amount에 초(0.2~5)를 넣어라.
7. 드래그는 action을 "drag"로 하고 x,y에 시작점, x2,y2에 끝점 좌표(0~1000)를 넣어라. 마우스를 옮기기만 할 때는 "move"에 x,y를 넣어라.
8. 결제·구매·송금·삭제·전송·비밀번호 입력·로그아웃처럼 되돌리기 어렵거나 돈·개인정보가 걸린 동작은 sensitive를 true로 해라.
9. 전체 목표를 다 이루었으면 "done": true 로 하고 message에 결과를 짧은 한국어로 적어라. 아직 할 일이 남았으면 "done": false. 같은 동작을 반복하지 말고, 막히면 다른 방법을 찾아라.
10. message에는 지금 하려는 동작을 다정하고 짧은 한국어 말풍선 문장으로 적어라. 예: "여기를 누를게요!", "검색창에 입력할게요!"

반드시 아래 형식의 JSON 객체 하나만 출력하라 (설명·코드블록 금지):
{{"thought": "간단한 한국어 계획", "action": "click|double_click|right_click|drag|move|type|hotkey|scroll|wait", "x": 500, "y": 500, "x2": 500, "y2": 500, "text": "", "keys": [], "amount": 0, "message": "말풍선 문장", "sensitive": false, "done": false}}
목표를 다 끝내면: {{"thought": "끝남", "action": "done", "done": true, "message": "다 했어요!"}}
"""


def is_groq_key(api_key: str) -> bool:
    """gsk_ 로 시작하는 키는 Groq API 키로 자동 인식한다."""
    return str(api_key or "").strip().startswith("gsk_")


def is_openrouter_key(api_key: str) -> bool:
    """sk-or- 로 시작하는 키는 OpenRouter API 키로 자동 인식한다."""
    return str(api_key or "").strip().startswith("sk-or-")


def is_openai_key(api_key: str) -> bool:
    """sk- 로 시작하는 키(OpenRouter sk-or- · Anthropic sk-ant- 제외)는 OpenAI API 키로 인식한다."""
    k = str(api_key or "").strip()
    return k.startswith("sk-") and not k.startswith("sk-or-") and not k.startswith("sk-ant-")


def is_openai_compat_key(api_key: str) -> bool:
    """OpenAI 호환 Chat Completions API(Groq · OpenRouter · OpenAI) 키인지 판단."""
    return is_groq_key(api_key) or is_openrouter_key(api_key) or is_openai_key(api_key)


def api_engine(api_key: str) -> str:
    """키 접두사로 어느 AI 엔진을 쓸지 정한다.
    (gsk_ → Groq, sk-or- → OpenRouter, sk- → OpenAI, 그 외(AIza…/AQ.…) → Gemini)"""
    if is_groq_key(api_key):
        return "Groq"
    if is_openrouter_key(api_key):
        return "OpenRouter"
    if is_openai_key(api_key):
        return "OpenAI"
    return "Gemini"


ENGINE_CHOICES = [
    ("auto", "자동 감지"),
    ("Gemini", "Gemini"),
    ("Groq", "Groq"),
    ("OpenRouter", "OpenRouter"),
    ("OpenAI", "OpenAI"),
]


def engine_for_key(api_key: str, override: str = "auto") -> str:
    """기본은 키 앞글자 자동 감지. 설정에서 직접 고른 엔진(override)이 있으면 그것을 쓴다."""
    ov = str(override or "auto").strip()
    for name in ("Gemini", "Groq", "OpenRouter", "OpenAI"):
        if ov.lower() == name.lower():
            return name
    return api_engine(api_key)


def _openai_compat_config(api_key: str, engine: str | None = None) -> dict:
    """OpenAI 호환 엔진별 URL·모델 목록(폴백 포함)·추가 헤더를 돌려준다."""
    engine = engine or api_engine(api_key)
    if engine == "Groq":
        return {
            "name": "Groq",
            "url": GROQ_API_URL,
            "vision_models": [GROQ_VISION_MODEL],
            "text_models": [GROQ_TEXT_MODEL] + GROQ_TEXT_FALLBACK_MODELS,
            "extra_headers": {},
            "json_mode": True,
        }
    if engine == "OpenRouter":
        return {
            "name": "OpenRouter",
            "url": OPENROUTER_API_URL,
            "vision_models": list(OPENROUTER_VISION_MODELS),
            "text_models": list(OPENROUTER_TEXT_MODELS),
            "extra_headers": {"HTTP-Referer": "https://dot1217.github.io/wingtap/", "X-Title": "WingTap"},
            "json_mode": False,
        }
    if engine == "OpenAI":
        return {
            "name": "OpenAI",
            "url": OPENAI_API_URL,
            "vision_models": [OPENAI_VISION_MODEL],
            "text_models": [OPENAI_TEXT_MODEL] + OPENAI_TEXT_FALLBACK_MODELS,
            "extra_headers": {},
            "json_mode": True,
        }
    return {}


def _image_data_url(image_bytes: bytes) -> str:
    """이미지 image_url 에 넣을 data URL. 가능하면 JPEG로 바꿔 용량을 줄인다."""
    if image_bytes[:3] == b"\xff\xd8\xff":
        mime = "image/jpeg"
    elif Image is None:
        mime = "image/png"
    else:
        try:
            img = Image.open(io.BytesIO(image_bytes))
            if img.mode not in ("RGB", "L"):
                img = img.convert("RGB")
            buf = io.BytesIO()
            img.save(buf, format="JPEG", quality=85)
            image_bytes = buf.getvalue()
            mime = "image/jpeg"
        except Exception:
            mime = "image/png"
    return f"data:{mime};base64,{base64.b64encode(image_bytes).decode('ascii')}"


def ask_openai_compat(api_key: str, prompt: str, image_png: bytes | None = None, timeout: int = 90,
                      model: str | None = None, json_mode: bool | None = None, engine: str | None = None) -> str:
    """Groq · OpenRouter · OpenAI 공통 Chat Completions 호출. 실패(종료 모델·한도)하면 다음 모델로 폴백."""
    cfg = _openai_compat_config(api_key, engine)
    if not cfg:
        raise RuntimeError("OpenAI 호환 API 키가 아니에요.")
    name = cfg["name"]
    if model:
        models = [model]
    elif image_png:
        models = list(cfg["vision_models"])
    else:
        models = list(cfg["text_models"])
    if json_mode is None:
        json_mode = bool(image_png)
    last_error = None
    for m in models:
        if image_png:
            content = [
                {"type": "text", "text": prompt},
                {"type": "image_url", "image_url": {"url": _image_data_url(image_png)}},
            ]
        else:
            content = prompt
        payload = {
            "model": m,
            "messages": [{"role": "user", "content": content}],
            "temperature": 0.1 if image_png else 0.3,
            "max_completion_tokens": 2048 if image_png else 1500,
        }
        if json_mode and cfg.get("json_mode"):
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json", "Authorization": f"Bearer {api_key.strip()}"}
        headers.update(cfg.get("extra_headers") or {})
        req = urllib.request.Request(
            cfg["url"],
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8", "replace"))
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            low = detail.lower()
            model_missing = any(k in low for k in (
                "model_not_found", "does not exist", "not found", "decommissioned",
                "no longer supported", "not a valid model",
            ))
            if e.code in (400, 404) and model_missing:
                last_error = RuntimeError(f"{name} 모델 '{m}'을(를) 찾지 못했어요. [{detail[:160]}]")
                continue
            if e.code == 402:
                last_error = RuntimeError(f"{name} 크레딧이 부족해 다음 모델로 다시 시도해요. [{detail[:160]}]")
                continue
            if e.code == 429:
                last_error = RuntimeError(f"{name} 사용 한도를 잠깐 넘었어요. 잠시 뒤에 다시 시도해 주세요. [{detail[:160]}]")
                continue
            if e.code in (400, 401, 403):
                hint = "API 키가 올바르지 않거나 권한이 없어요. ⚙ API 키에서 다시 확인해 주세요."
            else:
                hint = f"{name} 서버 오류({e.code})가 났어요."
            raise RuntimeError(f"{hint} [{detail[:160]}]")
        except urllib.error.URLError as e:
            raise RuntimeError(f"인터넷에 연결하지 못했어요: {e.reason}")
        try:
            choice = data["choices"][0]
            msg = choice.get("message", {}) or {}
            text = msg.get("content")
            if isinstance(text, list):
                text = "".join(p.get("text", "") for p in text if isinstance(p, dict))
            text = (text or "").strip()
            if not text:
                reason = choice.get("finish_reason", "UNKNOWN")
                raise RuntimeError(f"{name}가 빈 답을 보냈어요 (finish_reason={reason}). 다시 시도해 주세요.")
            return text
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(f"{name} 응답 형식이 예상과 달라요. 다시 시도해 주세요.")
    raise last_error or RuntimeError(f"{name} 모델을 찾지 못했어요.")


def ask_groq(api_key: str, prompt: str, image_png: bytes | None = None, timeout: int = 90,
             model: str | None = None, json_mode: bool | None = None) -> str:
    """Groq Chat Completions 호출. 이미지가 있으면 비전 모델(qwen), 없으면 텍스트 모델(gpt-oss)."""
    return ask_openai_compat(api_key, prompt, image_png=image_png, timeout=timeout, model=model, json_mode=json_mode)


def ask_ai(api_key: str, model: str, prompt: str, image_png: bytes | None = None, timeout: int = 90,
           engine: str | None = None) -> str:
    """엔진 선택: engine 인자(설정에서 직접 고름)가 있으면 우선, 없으면 키 접두사로 자동 선택.
    gsk_ → Groq, sk-or- → OpenRouter, sk- → OpenAI, 그 외 → Gemini."""
    eng = engine_for_key(api_key, engine or "auto")
    if eng in ("Groq", "OpenRouter", "OpenAI"):
        return ask_openai_compat(api_key, prompt, image_png=image_png, timeout=timeout, engine=eng)
    return ask_gemini(api_key, model, prompt, image_png or b"", timeout=timeout)


def _gemini_model_candidates(model: str) -> list:
    """요청 모델 → 404(종료·없음)면 gemini-3.8-flash → 3.6-flash → 3.5-flash-lite 순으로 폴백."""
    m = str(model or "").strip() or DEFAULT_MODEL
    if m in GEMINI_FALLBACK_MODELS:
        return GEMINI_FALLBACK_MODELS[GEMINI_FALLBACK_MODELS.index(m):]
    return [m] + [x for x in GEMINI_FALLBACK_MODELS if x != m]


def _is_gemini_model_missing(code: int, detail: str) -> bool:
    """Gemini 404(모델 없음/종료) 또는 400의 모델 관련 오류인지 판단."""
    if code == 404:
        return True
    if code != 400:
        return False
    low = (detail or "").lower()
    return any(k in low for k in ("not found", "not supported", "decommissioned", "no longer", "deprecated", "invalid model"))


def ask_gemini(api_key: str, model: str, prompt: str, image_png: bytes = b"", timeout: int = 90) -> str:
    parts = []
    if image_png:
        parts.append({"inlineData": {"mimeType": "image/png", "data": base64.b64encode(image_png).decode("ascii")}})
    parts.append({"text": prompt})
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": parts,
            }
        ],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    data_bytes = json.dumps(payload).encode("utf-8")
    last_error = None
    data = None
    for m in _gemini_model_candidates(model):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{m}:generateContent"
        req = urllib.request.Request(
            url,
            data=data_bytes,
            method="POST",
            headers={"Content-Type": "application/json", "x-goog-api-key": api_key.strip()},
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                raw = resp.read().decode("utf-8", "replace")
                data = json.loads(raw)
            break
        except urllib.error.HTTPError as e:
            detail = ""
            try:
                detail = e.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            if _is_gemini_model_missing(e.code, detail):
                last_error = RuntimeError(
                    f"모델 '{m}'을(를) 찾지 못했어요(종료되었을 수 있어요). "
                    f"⚙ API 키에서 모델을 {DEFAULT_MODEL}로 바꿔 보세요. [{detail[:160]}]"
                )
                continue
            if e.code in (400, 401, 403):
                hint = "API 키가 올바르지 않거나 권한이 없어요. ⚙ API 키에서 다시 확인해 주세요."
            elif e.code == 429:
                hint = "무료 사용 한도를 잠깐 넘었어요. 1분쯤 뒤에 다시 시도해 주세요."
            else:
                hint = f"Gemini 서버 오류({e.code})가 났어요."
            raise RuntimeError(f"{hint} [{detail[:160]}]")
        except urllib.error.URLError as e:
            raise RuntimeError(f"인터넷에 연결하지 못했어요: {e.reason}")
    else:
        raise last_error or RuntimeError("모델 이름을 찾지 못했어요.")

    try:
        cand = data["candidates"][0]
        parts = cand.get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought"))
        if not text.strip():
            reason = cand.get("finishReason", "UNKNOWN")
            raise RuntimeError(f"Gemini가 빈 답을 보냈어요 (finishReason={reason}). 다시 시도해 주세요.")
        return text
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("Gemini 응답 형식이 예상과 달라요. 다시 시도해 주세요.")


def _extract_json_candidates(text: str) -> list:
    """코드블록·앞뒤 설명이 섞인 답에서 JSON 객체 후보를 순서대로 뽑는다."""
    s = (text or "").strip()
    chunks = []
    for m in re.finditer(r"```(?:json|JSON)?\s*(.*?)```", s, re.S):
        block = m.group(1).strip()
        if block:
            chunks.append(block)
    chunks.append(s)
    out = []
    for cand in chunks:
        out.append(cand)
        start = cand.find("{")
        while start != -1:
            depth = 0
            in_str = False
            esc = False
            end = -1
            for i in range(start, len(cand)):
                ch = cand[i]
                if in_str:
                    if esc:
                        esc = False
                    elif ch == "\\":
                        esc = True
                    elif ch == '"':
                        in_str = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        end = i
                        break
            if end != -1:
                out.append(cand[start:end + 1])
                start = cand.find("{", end + 1)
            else:
                start = cand.find("{", start + 1)
    uniq = []
    for c in out:
        c = c.strip()
        if c and c not in uniq:
            uniq.append(c)
    return uniq


def parse_action_json(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json|JSON)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    last_err = None
    for cand in _extract_json_candidates(s):
        try:
            obj = json.loads(cand)
        except Exception as e:
            last_err = e
            continue
        if isinstance(obj, dict):
            return obj
        last_err = RuntimeError("AI 답이 JSON 객체가 아니에요.")
    raise RuntimeError(f"AI 답을 JSON으로 읽지 못했어요: {s[:120]}") from last_err


# ---------------------------------------------------------------------------
# Esc 3연타 비상정지 감지 (Windows 전역 / macOS는 pynput 있으면)
# ---------------------------------------------------------------------------
class EscGuard(threading.Thread):
    def __init__(self, on_triple):
        super().__init__(daemon=True)
        self.on_triple = on_triple
        self._halt = threading.Event()

    def stop(self):
        self._halt.set()

    def run(self):  # pragma: no cover - OS 의존
        if IS_WIN:
            try:
                import ctypes

                user32 = ctypes.windll.user32
                presses = []
                while not self._halt.is_set():
                    if user32.GetAsyncKeyState(0x1B) & 0x8000:  # VK_ESCAPE
                        now = time.time()
                        presses = [t for t in presses if now - t < 1.3] + [now]
                        if len(presses) >= 3:
                            presses = []
                            try:
                                self.on_triple()
                            except Exception:
                                pass
                        time.sleep(0.28)
                    time.sleep(0.03)
            except Exception:
                return
        else:
            try:
                from pynput import keyboard  # type: ignore

                state = {"n": 0, "t": 0.0}

                def on_press(key):
                    try:
                        if key == keyboard.Key.esc:
                            now = time.time()
                            state["n"] = state["n"] + 1 if now - state["t"] < 1.3 else 1
                            state["t"] = now
                            if state["n"] >= 3:
                                state["n"] = 0
                                try:
                                    self.on_triple()
                                except Exception:
                                    pass
                    except Exception:
                        pass

                listener = keyboard.Listener(on_press=on_press)
                listener.daemon = True
                listener.start()
                while not self._halt.is_set():
                    time.sleep(0.2)
                listener.stop()
            except Exception:
                # pynput이 없으면 Esc 감지는 않는 대신 '■ 중지' 버튼과 FAILSAFE가 맡아요.
                return


# ---------------------------------------------------------------------------
# AI 커서 애니메이션 수학 (GUI 없이도 단위테스트 가능)
# ---------------------------------------------------------------------------
CURSOR_GLOW = "#38bdf8"
# 화살표 커서 모양 (꼭짓점이 (0,0) = 클릭 지점). index.html 데모의 가상 커서와 같은 모양.
CURSOR_ARROW = ((0.0, 0.0), (26.0, 11.6), (15.4, 14.8), (10.8, 26.0))


def ease_in_out_cubic(p: float) -> float:
    """0~1 진행률을 부드러운 가속·감속 곡선으로 바꾼다 (데모와 같은 곡선)."""
    p = max(0.0, min(1.0, float(p)))
    if p < 0.5:
        return 4.0 * p * p * p
    return 1.0 - ((-2.0 * p + 2.0) ** 3) / 2.0


def cursor_point(sx: float, sy: float, tx: float, ty: float, p: float):
    """시작점 → 도착점까지 ease_in_out_cubic 곡선 위의 (x, y)."""
    e = ease_in_out_cubic(p)
    return sx + (tx - sx) * e, sy + (ty - sy) * e


def fly_duration_ms(sx, sy, tx, ty, min_ms: int = 360, max_ms: int = 680) -> int:
    """거리에 비례한 AI 커서 이동 시간(ms). 가까우면 짧게, 멀면 길게."""
    dist = math.hypot(float(tx) - float(sx), float(ty) - float(sy))
    return int(round(max(min_ms, min(max_ms, min_ms + dist * 0.42))))


def arrow_points(x: float, y: float, scale: float = 1.0):
    """화살표 커서의 폴리곤 좌표 목록. 꼭짓점(팁)이 (x, y)에 오게 한다."""
    s = max(0.05, float(scale))
    pts = []
    for dx, dy in CURSOR_ARROW:
        pts.extend((x + dx * s, y + dy * s))
    return pts


# ---------------------------------------------------------------------------
# 화면 위 투명 오버레이 (동그라미 + 말풍선 + AI 커서)
# ---------------------------------------------------------------------------
class Overlay:
    CHROMA = "#ff00ff"

    def __init__(self, root):
        self.root = root
        self.sw = root.winfo_screenwidth()
        self.sh = root.winfo_screenheight()
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.geometry(f"{self.sw}x{self.sh}+0+0")
        try:
            self.win.attributes("-topmost", True)
        except Exception:
            pass

        if IS_WIN:
            bg = self.CHROMA
        elif IS_MAC:
            bg = "systemTransparent"
        else:
            bg = "#0b1220"

        self.canvas = tk.Canvas(self.win, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)

        # AI 전용 커서 상태 (빛나는 화살표 + 클릭 리플). 화면 가운데쯤에서 출발한다.
        self._ai_x = float(self.sw) * 0.5
        self._ai_y = float(self.sh) * 0.55
        self._ai_anim_job = None
        self._ai_gen = 0
        self.cursor_color = CURSOR_GLOW
        self.cursor_speed = 1.0

        if IS_WIN:
            try:
                self.win.attributes("-transparentcolor", self.CHROMA)
            except Exception:
                pass
        elif IS_MAC:
            try:
                self.win.attributes("-transparent", True)
            except Exception:
                try:
                    self.win.attributes("-alpha", 0.4)
                except Exception:
                    pass
        else:
            try:
                self.win.attributes("-alpha", 0.4)
            except Exception:
                pass

        self.win.withdraw()
        self.win.update_idletasks()
        self._click_through()

    def _click_through(self):
        """Windows에서 오버레이가 마우스 클릭을 가로채지 않도록 통과 처리."""
        if not IS_WIN:
            return
        try:
            import ctypes

            hwnd = ctypes.windll.user32.GetParent(self.win.winfo_id()) or self.win.winfo_id()
            GWL_EXSTYLE = -20
            WS_EX_LAYERED = 0x00080000
            WS_EX_TRANSPARENT = 0x00000020
            WS_EX_NOACTIVATE = 0x08000000
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE
            )
        except Exception:
            pass

    def show(self):
        try:
            self.win.deiconify()
            self.win.lift()
            self.win.attributes("-topmost", True)
            self._click_through()
        except Exception:
            pass

    def hide(self):
        try:
            self.win.withdraw()
        except Exception:
            pass

    def clear(self):
        self._cancel_ai_job()
        self._ai_gen = getattr(self, "_ai_gen", 0) + 1
        try:
            self.canvas.delete("all")
        except Exception:
            pass

    # -- AI 전용 커서 (빛나는 화살표 + 클릭 리플) ----------------------------
    def set_cursor_style(self, color=None, speed=None):
        """설정 탭에서 고른 AI 커서 색상·속도를 반영한다."""
        if color and isinstance(color, str):
            self.cursor_color = color
        if speed is not None:
            try:
                self.cursor_speed = max(0.3, min(3.0, float(speed)))
            except Exception:
                pass

    def _glow(self):
        return getattr(self, "cursor_color", CURSOR_GLOW) or CURSOR_GLOW

    def _cursor_speed(self):
        try:
            return max(0.3, min(3.0, float(getattr(self, "cursor_speed", 1.0))))
        except Exception:
            return 1.0

    def _cancel_ai_job(self):
        job = getattr(self, "_ai_anim_job", None)
        if job is not None:
            try:
                self.win.after_cancel(job)
            except Exception:
                pass
        self._ai_anim_job = None

    def _draw_ai_cursor(self, x=None, y=None, scale: float = 1.0):
        """빛나는 AI 화살표 커서를 (x, y)에 그린다. 화살표 꼭짓점(팁)이 (x, y)."""
        if x is None:
            x = self._ai_x
        if y is None:
            y = self._ai_y
        x, y = float(x), float(y)
        s = max(0.2, float(scale))
        c = self.canvas
        try:
            c.delete("aicursor")
        except Exception:
            pass
        # 빛무리(글로우): 하늘색 원 3겹
        glow = self._glow()
        for r, stipple in ((26, "gray12"), (17, "gray25"), (9, "gray50")):
            try:
                c.create_oval(x - r, y - r, x + r, y + r, fill=glow, outline=glow,
                              width=1, stipple=stipple, tags=("aicursor", "aicursor_glow"))
            except Exception:
                c.create_oval(x - r, y - r, x + r, y + r, fill=glow, outline=glow,
                              width=1, tags=("aicursor", "aicursor_glow"))
        pts = arrow_points(x, y, s)
        # 화살표 테두리 글로우 + 흰색 화살표 + 진한 외곽선
        c.create_polygon(pts, fill=glow, outline=glow, width=6, joinstyle="round",
                         tags=("aicursor", "aicursor_glow"))
        c.create_polygon(pts, fill="#ffffff", outline="#0f172a", width=2, joinstyle="round",
                         tags=("aicursor", "aicursor_arrow"))
        try:
            c.tag_raise("aicursor")
        except Exception:
            pass

    def fly_cursor(self, tx, ty, duration_ms=None, done=None):
        """AI 커서를 현재 위치에서 (tx, ty)까지 부드럽게 날려 보낸다."""
        tx = float(max(4, min(self.sw - 4, tx)))
        ty = float(max(4, min(self.sh - 4, ty)))
        sx, sy = float(self._ai_x), float(self._ai_y)
        if duration_ms is None:
            duration_ms = fly_duration_ms(sx, sy, tx, ty) / self._cursor_speed()
        duration_ms = int(max(1, duration_ms))
        self._cancel_ai_job()
        gen = self._ai_gen
        t0 = time.perf_counter()

        def _step():
            self._ai_anim_job = None
            if gen != self._ai_gen:
                return
            elapsed = (time.perf_counter() - t0) * 1000.0
            p = 1.0 if elapsed >= duration_ms else elapsed / float(duration_ms)
            px, py = cursor_point(sx, sy, tx, ty, p)
            self._ai_x, self._ai_y = px, py
            self._draw_ai_cursor(px, py, 1.0)
            if p < 1.0:
                try:
                    self._ai_anim_job = self.win.after(15, _step)
                except Exception:
                    pass
            elif done is not None:
                done()

        _step()

    def _animate_press(self, gen=None, duration_ms: int = 240):
        """클릭 순간 AI 커서가 살짝 눌리는(작아지는) 효과."""
        if gen is None:
            gen = self._ai_gen
        t0 = time.perf_counter()

        def _step():
            self._ai_anim_job = None
            if gen != self._ai_gen:
                return
            elapsed = (time.perf_counter() - t0) * 1000.0
            p = 1.0 if elapsed >= duration_ms else elapsed / float(duration_ms)
            k = math.sin(min(1.0, p / 0.92) * math.pi)  # 0 → 1 → 0
            self._draw_ai_cursor(self._ai_x, self._ai_y, 1.0 - 0.28 * max(0.0, k))
            if p < 1.0:
                try:
                    self._ai_anim_job = self.win.after(15, _step)
                except Exception:
                    pass
            else:
                self._draw_ai_cursor(self._ai_x, self._ai_y, 1.0)

        _step()

    def _ripple_ring(self, x, y, delay_ms: int = 0, max_r: float = 46.0, duration_ms: int = 560):
        """클릭 지점에서 퍼져 나가는 물결 링 하나."""
        gen = self._ai_gen
        item = {"id": None, "t0": 0.0}

        def _start():
            if gen != self._ai_gen:
                return
            try:
                item["id"] = self.canvas.create_oval(x - 7, y - 7, x + 7, y + 7, outline="#ffffff",
                                                      width=4, tags=("airipple",))
            except Exception:
                return
            item["t0"] = time.perf_counter()

            def _step():
                if gen != self._ai_gen or item["id"] is None:
                    return
                elapsed = (time.perf_counter() - item["t0"]) * 1000.0
                p = 1.0 if elapsed >= duration_ms else elapsed / float(duration_ms)
                r = 7.0 + (max_r - 7.0) * (p ** 0.7)
                width = max(0.8, 4.0 * (1.0 - p))
                col = "#ffffff" if p < 0.3 else self._glow()
                try:
                    self.canvas.coords(item["id"], x - r, y - r, x + r, y + r)
                    self.canvas.itemconfigure(item["id"], outline=col, width=width)
                except Exception:
                    item["id"] = None
                    return
                if p >= 1.0:
                    try:
                        self.canvas.delete(item["id"])
                    except Exception:
                        pass
                    item["id"] = None
                    return
                try:
                    self.win.after(15, _step)
                except Exception:
                    pass

            _step()

        if delay_ms > 0:
            try:
                self.win.after(int(delay_ms), _start)
            except Exception:
                _start()
        else:
            _start()

    def ripple_click(self, x, y, rings: int = 2):
        """클릭 지점에 리플(물결)과 커서 눌림 효과를 재생한다."""
        x = float(max(4, min(self.sw - 4, x)))
        y = float(max(4, min(self.sh - 4, y)))
        self._ai_x, self._ai_y = x, y
        gen = self._ai_gen
        self._cancel_ai_job()
        self._animate_press(gen)
        for i in range(max(1, int(rings))):
            self._ripple_ring(x, y, delay_ms=110 * i)
        try:
            self.canvas.tag_raise("airipple")
        except Exception:
            pass

    def _drag_cursor_to(self, x1, y1, x2, y2, color=GREEN):
        """드래그: 커서가 시작점에서 끝점까지 끌고 가며 빛나는 궤적을 남긴다."""
        gen = self._ai_gen
        try:
            trail = self.canvas.create_line(x1, y1, x1, y1, fill=self._glow(), width=5,
                                            capstyle="round", tags=("aitrail",))
        except Exception:
            trail = None
        dur = max(260, fly_duration_ms(x1, y1, x2, y2, min_ms=320, max_ms=760) / self._cursor_speed())
        t0 = time.perf_counter()

        def _step():
            self._ai_anim_job = None
            if gen != self._ai_gen:
                return
            elapsed = (time.perf_counter() - t0) * 1000.0
            p = 1.0 if elapsed >= dur else elapsed / float(dur)
            px, py = cursor_point(x1, y1, x2, y2, p)
            self._ai_x, self._ai_y = px, py
            self._draw_ai_cursor(px, py, 1.0)
            if trail is not None:
                try:
                    self.canvas.coords(trail, x1, y1, px, py)
                    self.canvas.tag_lower(trail, "aicursor")
                except Exception:
                    pass
            if p < 1.0:
                try:
                    self._ai_anim_job = self.win.after(15, _step)
                except Exception:
                    pass
            else:
                self.ripple_click(x2, y2)

        _step()

    def _start_ai_cursor(self, x, y, x2=None, y2=None, color=GREEN, action=None):
        """동작 종류에 맞게 AI 커서를 (x, y)로 날리고, 도착하면 클릭/드래그 효과."""
        act = str(action or "").strip().lower()
        tx, ty = float(x), float(y)

        def _arrived():
            if act == "double_click":
                self.ripple_click(tx, ty)
                try:
                    self.win.after(260, lambda: self.ripple_click(tx, ty, rings=1) if self._ai_gen == gen else None)
                except Exception:
                    pass
            elif act == "drag" and x2 is not None and y2 is not None:
                self._drag_cursor_to(tx, ty, float(x2), float(y2), color)
            elif act in ("click", "right_click", "move"):
                self.ripple_click(tx, ty)

        gen = self._ai_gen
        self.fly_cursor(tx, ty, done=_arrived)

    # -- 그리기 도우미 ------------------------------------------------------
    def _rounded_rect(self, x1, y1, x2, y2, r, **kw):
        r = min(r, (x2 - x1) / 2, (y2 - y1) / 2)
        pts = [
            x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
            x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
            x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
        ]
        return self.canvas.create_polygon(pts, smooth=True, **kw)

    def _wrap(self, msg: str, width: int = 30):
        lines = []
        for para in str(msg).split("\n"):
            wrapped = textwrap.wrap(para, width=width) or [""]
            lines.extend(wrapped)
        return lines[:6]

    def _bubble_size(self, lines, fs=15):
        w = max(150, max(int(len(line) * fs * 1.05) for line in lines) + 44)
        w = min(w, self.sw - 24)
        h = int(len(lines) * (fs + 10) + 22)
        return w, h

    def _draw_bubble(self, lines, bx, by, color, fs=13):
        """v2.0: 다크 글래스 말풍선 — 얇고 부드러운 테두리 (빨간 큰 말풍선 없음)."""
        w, h = self._bubble_size(lines, fs)
        bx = max(10, min(self.sw - w - 10, bx))
        by = max(10, min(self.sh - h - 10, by))
        edge = soft_accent(color)
        self._rounded_rect(bx, by, bx + w, by + h, 16, fill=GLASS, outline=edge, width=2)
        self.canvas.create_text(
            bx + w / 2, by + h / 2, text="\n".join(lines), fill=TEXT,
            font=kfont(fs, True), justify="center",
        )
        return bx, by, w, h

    # -- 공개 API -----------------------------------------------------------
    def show_annotation(self, x, y, message="여기를 누를게요!", color=GREEN, action=None, x2=None, y2=None):
        """(x, y) 픽셀 좌표에 동그라미 + 말풍선을 띄우고 AI 커서도 날아가 가리키게 한다."""
        self.clear()
        x = int(max(20, min(self.sw - 20, x)))
        y = int(max(20, min(self.sh - 20, y)))
        r = 42

        # 바깥 물결 링 2개 + 두꺼운 동그라미 + 가운데 점
        self.canvas.create_oval(x - r - 20, y - r - 20, x + r + 20, y + r + 20, outline=color, width=2)
        self.canvas.create_oval(x - r - 9, y - r - 9, x + r + 9, y + r + 9, outline=color, width=2)
        self.canvas.create_oval(x - r, y - r, x + r, y + r, outline=color, width=6)
        self.canvas.create_oval(x - 6, y - 6, x + 6, y + 6, fill=color, outline="")

        edge = soft_accent(color)
        lines = self._wrap(message or "여기를 누를게요!")
        w, h = self._bubble_size(lines, 13)

        bx = x + r + 24
        by = y - h - 18
        if bx + w > self.sw - 12:
            bx = x - w - r - 24
        if bx < 12:
            bx = max(10, min(self.sw - w - 10, x - w // 2))
        if by < 12:
            by = y + r + 20
        if by + h > self.sh - 12:
            by = self.sh - h - 12
        bx, by, w, h = self._draw_bubble(lines, bx, by, edge, 13)

        # 말풍선 꼬리 (동그라미 쪽을 가리키는 삼각형)
        tx = bx + w / 2
        if by + h <= y:  # 말풍선이 위에 있음
            tip_y = by + h
            self.canvas.create_polygon(tx - 11, tip_y - 2, tx + 11, tip_y - 2, x, y - r - 4,
                                       fill=GLASS, outline=edge, width=2)
        else:  # 말풍선이 아래에 있음
            tip_y = by
            self.canvas.create_polygon(tx - 11, tip_y + 2, tx + 11, tip_y + 2, x, y + r + 4,
                                       fill=GLASS, outline=edge, width=2)
        self.canvas.tag_raise("current")
        # 꼬리가 글자를 덮지 않도록 말풍선 다시 그림
        self._rounded_rect(bx, by, bx + w, by + h, 16, fill=GLASS, outline=edge, width=2)
        self.canvas.create_text(bx + w / 2, by + h / 2, text="\n".join(lines), fill=TEXT,
                                font=kfont(13, True), justify="center")
        self.show()
        self._start_ai_cursor(x, y, x2, y2, color, action)

    def show_countdown(self, number, message="잠시 후 실행할게요"):
        self.clear()
        cx, cy = self.sw // 2, self.sh // 2
        rr = 86
        self.canvas.create_oval(cx - rr - 12, cy - rr - 12, cx + rr + 12, cy + rr + 12, outline=AMBER, width=3)
        self.canvas.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill="#0f172a", outline=AMBER, width=8)
        self.canvas.create_text(cx, cy - 6, text=str(number), fill="#ffffff", font=kfont(60, True))
        lines = self._wrap(message, 30)
        w, h = self._bubble_size(lines, 14)
        self._draw_bubble(lines, cx - w // 2, cy + rr + 26, AMBER, 14)
        self.show()

    def show_card(self, message, color=SKY):
        """동그라미 없이 화면 가운데 다크 글래스 안내 카드 한 장만 (v2.0: 짧은 한국어 한 줄)."""
        self.clear()
        text = str(message or "").strip() or "잠깐 문제가 생겼어요"
        lines = self._wrap(text, 34)
        w, h = self._bubble_size(lines, 13)
        cx, cy = self.sw // 2, int(self.sh * 0.40)
        bx = max(12, min(self.sw - w - 12, cx - w // 2))
        by = max(12, min(self.sh - h - 12, cy - h // 2))
        self._draw_bubble(lines, bx, by, soft_accent(color), 13)
        self.show()


# ---------------------------------------------------------------------------
# OS 동작 도우미 (매크로 모드)
# ---------------------------------------------------------------------------
CREATE_NO_WINDOW = 0x08000000 if IS_WIN else 0


def open_app(kind: str):
    if kind == "notepad":
        if IS_WIN:
            subprocess.Popen(["notepad.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "TextEdit"])
        else:
            subprocess.Popen(["gedit"])
    elif kind == "calc":
        if IS_WIN:
            subprocess.Popen(["calc.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", "-a", "Calculator"])
        else:
            subprocess.Popen(["gnome-calculator"])
    elif kind == "chrome":
        if IS_WIN:
            try:
                subprocess.Popen(["cmd", "/c", "start", "", "chrome"], creationflags=CREATE_NO_WINDOW)
            except Exception:
                webbrowser.open("https://www.google.com")
        elif IS_MAC:
            try:
                subprocess.Popen(["open", "-a", "Google Chrome"])
            except Exception:
                webbrowser.open("https://www.google.com")
        else:
            webbrowser.open("https://www.google.com")
    elif kind == "explorer":
        if IS_WIN:
            subprocess.Popen(["explorer.exe"])
        elif IS_MAC:
            subprocess.Popen(["open", str(Path.home())])
        else:
            subprocess.Popen(["xdg-open", str(Path.home())])
    elif kind == "settings":
        if IS_WIN:
            subprocess.Popen(["cmd", "/c", "start", "", "ms-settings:"], creationflags=CREATE_NO_WINDOW)
        elif IS_MAC:
            subprocess.Popen(["open", "x-apple.systempreferences:"])
        else:
            subprocess.Popen(["gnome-control-center"])


def adjust_volume(delta=None, mute=False):
    if IS_MAC:
        if mute:
            subprocess.run(
                ["osascript", "-e", "set volume output muted not (output muted of (get volume settings))"],
                check=False,
            )
        else:
            script = (
                "set cur to output volume of (get volume settings)\n"
                f"set volume output volume (cur + {int(delta or 0)})\n"
            )
            subprocess.run(["osascript", "-e", script], check=False)
    else:
        key = "volumemute" if mute else ("volumeup" if (delta or 0) > 0 else "volumedown")
        for _ in range(1 if mute else 5):
            pyautogui.press(key)
            time.sleep(0.06)


def take_screenshot() -> Path:
    folder = Path.home() / "Desktop"
    if not folder.exists():
        folder = Path.home()
    path = folder / f"wingtap_screenshot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    with mss.mss() as sct:
        sct.shot(output=str(path))
    return path


def josa(word: str, pair: str = "을/를") -> str:
    """한국어 조사 선택: 받침이 있으면 앞 글자(을/은/이), 없으면 뒤 글자(를/는/가)."""
    a, b = pair.split("/")
    w = (word or "").strip()
    if not w:
        return a
    ch = w[-1]
    if "가" <= ch <= "힣":
        has_batchim = (ord(ch) - 0xAC00) % 28 != 0
        return a if has_batchim else b
    return a


def extract_query(text: str, keyword_pattern: str) -> str:
    s = re.sub(keyword_pattern, " ", text, count=1).strip()
    # 키워드 뒤에 붙은 '에서/으로/에/좀'만 (공백이 있을 때) 떼어 낸다. ('로블록스'의 '로'를 먹지 않도록)
    s = re.sub(r"^(에서|으로|로|에|좀)\s+", "", s)
    s = re.sub(
        r"(검색해\s*줘|검색해|검색|찾아\s*줘|찾아|틀어\s*줘|틀어|들려\s*줘|들려|보여\s*줘|보여|"
        r"재생해\s*줘|재생|켜\s*줘|켜|열어\s*줘|열어|해\s*줘)\s*$",
        "",
        s,
    ).strip()
    s = re.sub(r"\s*(에서|으로|로|에|좀)\s*$", "", s)
    return re.sub(r"\s+", " ", s).strip(" '\"“”‘’")


# ---------------------------------------------------------------------------
# v2.0 UI 도우미 — 색 계산 · 둥근 사각형 · 플랫 칩 · 둥근 버튼 · 마스코트 창
# ---------------------------------------------------------------------------
def mix_color(a: str, b: str, t: float) -> str:
    """두 #rrggbb 색을 t(0=a, 1=b) 비율로 섞는다."""
    try:
        a = str(a).lstrip("#")[:6]
        b = str(b).lstrip("#")[:6]
        t = max(0.0, min(1.0, float(t)))
        ca = [int(a[i:i + 2], 16) for i in (0, 2, 4)]
        cb = [int(b[i:i + 2], 16) for i in (0, 2, 4)]
        cc = [int(round(ca[i] + (cb[i] - ca[i]) * t)) for i in range(3)]
        return "#%02x%02x%02x" % tuple(max(0, min(255, v)) for v in cc)
    except Exception:
        return a if isinstance(a, str) and a.startswith("#") else "#7DD3FC"


def soft_accent(color: str) -> str:
    """강렬한 원색(빨강·노랑 등)을 다크 글래스 위에 어울리는 부드러운 색으로 바꾼다."""
    c = str(color or "").strip().lower()
    mapping = {
        "#ef4444": SOFT_ROSE, "#dc2626": SOFT_ROSE, "#b91c1c": SOFT_ROSE,
        "#f59e0b": SOFT_AMBER, "#facc15": SOFT_AMBER, "#fbbf24": SOFT_AMBER,
        "#22c55e": SOFT_GREEN, "#16a34a": SOFT_GREEN, "#34d399": SOFT_GREEN,
        "#38bdf8": SOFT_SKY, "#0ea5e9": SOFT_SKY,
    }
    return mapping.get(c, color if isinstance(color, str) and color.startswith("#") else SOFT_SKY)


def rr_points(x1: float, y1: float, x2: float, y2: float, r: float) -> list:
    """둥근 사각형 폴리곤 좌표 (tk Canvas create_polygon(smooth=True) 용)."""
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    return [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]


def _no_activate(win) -> None:
    """Windows: 마스코트 창을 클릭해도 메인 입력창 포커스를 뺏지 않게 한다."""
    if not IS_WIN:
        return
    try:
        import ctypes

        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_NOACTIVATE = 0x08000000
        WS_EX_TOOLWINDOW = 0x00000080
        style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW)
    except Exception:
        pass


if tk is not None:
    class RoundedButton(tk.Canvas):
        """둥근 모서리 플랫 버튼 — 기본 tk.Button 의 투박한 입체 테두리를 대신한다."""

        def __init__(self, parent, text, command=None, *, height=32, radius=16, fill=GLASS_HI,
                     hover=GLASS_DIM, fg=TEXT, border=None, font=None, padx=14, **kw):
            parent_bg = GLASS
            try:
                parent_bg = parent.cget("bg")
            except Exception:
                pass
            super().__init__(parent, width=10, height=height, bg=parent_bg, highlightthickness=0, bd=0,
                             cursor="hand2", **kw)
            self._text = str(text)
            self._command = command
            self._fill = fill
            self._hover = hover
            self._fg = fg
            self._border = border
            self._radius = radius
            self._padx = padx
            self._height = height
            self._font = font or kfont(9, True)
            self._enabled = True
            self._w = self._measure() + padx * 2
            self.configure(width=self._w)
            self.bind("<Button-1>", self._click)
            self.bind("<Enter>", lambda e: self._hover_on())
            self.bind("<Leave>", lambda e: self._hover_off())
            self._draw(self._fill)

        def _measure(self):
            try:
                import tkinter.font as tkfont

                fam = "Malgun Gothic" if IS_WIN else ("Apple SD Gothic Neo" if IS_MAC else "Noto Sans CJK KR")
                f = tkfont.Font(family=fam, size=self._font[1],
                                weight="bold" if len(self._font) > 2 and self._font[2] == "bold" else "normal")
                return int(f.measure(self._text)) + 4
            except Exception:
                return len(self._text) * 9

        def _draw(self, fill):
            try:
                self.delete("all")
            except Exception:
                pass
            w, h = self._w, self._height
            pts = rr_points(1, 1, w - 1, h - 1, min(self._radius, h / 2))
            edge = self._border or fill
            self.create_polygon(pts, smooth=True, splinesteps=24, fill=fill, outline=edge, width=1)
            fg = self._fg if self._enabled else TEXT_FAINT
            self.create_text(w / 2, h / 2, text=self._text, fill=fg, font=self._font)

        def _click(self, _e=None):
            if self._enabled and self._command is not None:
                try:
                    self._command()
                except Exception:
                    traceback.print_exc()

        def _hover_on(self):
            if self._enabled:
                self._draw(self._hover)

        def _hover_off(self):
            self._draw(self._fill)

        def set_text(self, text):
            self._text = str(text)
            self._w = max(self._w, self._measure() + self._padx * 2)
            self.configure(width=self._w)
            self._draw(self._fill)

        def set_enabled(self, flag):
            self._enabled = bool(flag)
            try:
                self.configure(cursor="hand2" if flag else "arrow")
            except Exception:
                pass
            self._draw(self._fill if flag else mix_color(self._fill, GLASS, 0.55))
else:  # pragma: no cover - tkinter 없는 테스트 환경
    RoundedButton = None


def make_chip(parent, text, command=None, *, selected=False, accent=SOFT_SKY, font=None, padx=9, pady=3):
    """다크 글래스 위의 작은 선택 칩 (라운드 대신 플랫하지만 납작하고 조용한 모양)."""
    f = font or kfont(8, True if selected else False)
    lbl = tk.Label(
        parent, text=text,
        bg=accent if selected else GLASS_HI,
        fg="#081120" if selected else TEXT_DIM,
        font=f, padx=padx, pady=pady, cursor="hand2",
    )
    lbl._accent = accent
    lbl._base_font = f
    lbl._selected = bool(selected)
    if command is not None:
        lbl.bind("<Button-1>", lambda e: command())
        lbl.bind("<Enter>", lambda e: None if getattr(lbl, "_selected", False) else lbl.configure(bg=GLASS_DIM, fg=TEXT))
        lbl.bind("<Leave>", lambda e: None if getattr(lbl, "_selected", False) else lbl.configure(bg=GLASS_HI, fg=TEXT_DIM))
    return lbl


def style_chip(lbl, selected, accent=None) -> None:
    try:
        acc = accent or getattr(lbl, "_accent", SOFT_SKY)
        lbl._accent = acc
        lbl._selected = bool(selected)
        bf = getattr(lbl, "_base_font", kfont(8, False))
        lbl.configure(bg=acc if selected else GLASS_HI, fg="#081120" if selected else TEXT_DIM,
                      font=(bf[0], bf[1], "bold" if selected else "normal"))
    except Exception:
        pass


# ---------------------------------------------------------------------------
# 마스코트 창 (v2.0) — 작은 frameless 캐릭터 + 말풍선
#   · 상태를 이모지 없이 눈·입 모양·움직임으로 보여 준다 (대기/듣는 중/일하는 중/완료/오류)
#   · 드래그로 옮기고, 두 번 클릭하면 숨긴다. 위치는 config.json 에 저장된다.
# ---------------------------------------------------------------------------
class MascotWindow:
    WIN_W, WIN_H = 268, 172
    BODY = 96
    CHROMA = "#ff00ff"
    INK = "#1B2740"

    def __init__(self, root, app, character, visible=True, pos=None):
        self.root = root
        self.app = app
        self.char = character
        self.visible = bool(visible)
        self._photo = None
        self._state = "idle"
        self._bubble_text = ""
        self._bubble_until = 0.0
        self._blink_until = 0.0
        self._next_blink = time.time() + 2.6
        self._drag = {"x": 0, "y": 0}
        self._moved = False
        self._cx = self.WIN_W // 2
        self._cy = self.WIN_H - 8 - self.BODY // 2
        bg = self.CHROMA if IS_WIN else GLASS
        self._win = tk.Toplevel(root)
        self._win.overrideredirect(True)
        try:
            self._win.configure(bg=bg)
            self._win.attributes("-topmost", True)
        except Exception:
            pass
        if IS_WIN:
            try:
                self._win.wm_attributes("-transparentcolor", self.CHROMA)
            except Exception:
                pass
        self.canvas = tk.Canvas(self._win, width=self.WIN_W, height=self.WIN_H, bg=bg, highlightthickness=0, bd=0)
        self.canvas.pack()
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Double-Button-1>", self._on_double)
        self.set_character(character, greet=False)
        self._place(pos)
        if self.visible:
            self.show()
        else:
            self.hide()
        self._tick()

    # -- 창 관리 ------------------------------------------------------------
    def _place(self, pos=None):
        try:
            sw = self._win.winfo_screenwidth()
            sh = self._win.winfo_screenheight()
        except Exception:
            sw, sh = 1920, 1080
        x = y = None
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                x, y = int(pos[0]), int(pos[1])
            except Exception:
                x = y = None
        if x is None:
            x = max(12, sw - self.WIN_W - 28)
            y = max(12, sh - self.WIN_H - 96)
        x = max(0, min(sw - self.WIN_W, x))
        y = max(0, min(sh - self.WIN_H, y))
        try:
            self._win.geometry(f"{self.WIN_W}x{self.WIN_H}+{x}+{y}")
        except Exception:
            pass

    def show(self):
        self.visible = True
        try:
            self._win.deiconify()
            self._win.lift()
            self._win.attributes("-topmost", True)
            _no_activate(self._win)
        except Exception:
            pass

    def hide(self):
        self.visible = False
        try:
            self._win.withdraw()
        except Exception:
            pass

    # -- 캐릭터 / 상태 / 말풍선 -------------------------------------------
    def set_character(self, char, greet=True):
        self.char = char
        self._photo = None
        # 기본 자모(ㅊ·ㅇ·ㄱ·ㄴ·ㅎ·ㅋ)는 Canvas 벡터로 그린다(투명 색 열쇠 가장자리 깨짐 없음).
        # 사용자가 PNG만 넣어 추가한 새 글자는 이미지 파일을 그대로 읽는다.
        if str(char.get("glyph") or "") in GLYPH_STROKES:
            self._photo = None
        else:
            try:
                img_path = CHARACTERS_DIR / str(char.get("image") or "")
                if img_path.suffix.lower() in (".png", ".gif") and img_path.exists() and Image is not None:
                    from PIL import ImageTk

                    im = Image.open(img_path).convert("RGBA")
                    im = im.resize((self.BODY, self.BODY), Image.LANCZOS)
                    self._photo = ImageTk.PhotoImage(im, master=self._win)
            except Exception:
                self._photo = None
        if greet:
            self.say(persona_line(char, "greeting", rng=random), mood="greeting")
        self._redraw()

    def set_state(self, state):
        self._state = state if state in ("idle", "listening", "working", "done", "error") else "idle"
        self._redraw()

    def say(self, text, mood=None, ms=4200):
        if mood in ("idle", "greeting"):
            self._state = "idle"
        elif mood in ("listening", "working", "done", "error"):
            self._state = mood
        elif mood in ("thinking", "ack"):
            self._state = "idle" if mood == "ack" else "working"
        self._bubble_text = str(text or "").strip()
        self._bubble_until = time.time() + max(0.6, ms / 1000.0)
        self._redraw()

    # -- 드래그 · 숨기기 ----------------------------------------------------
    def _on_press(self, e):
        self._drag["x"] = e.x_root - self._win.winfo_x()
        self._drag["y"] = e.y_root - self._win.winfo_y()
        self._moved = False

    def _on_drag(self, e):
        self._moved = True
        try:
            self._win.geometry(f"+{e.x_root - self._drag['x']}+{e.y_root - self._drag['y']}")
        except Exception:
            pass

    def _on_release(self, _e=None):
        if self._moved:
            try:
                x, y = self._win.winfo_x(), self._win.winfo_y()
                if self.app is not None:
                    self.app.on_mascot_moved(x, y)
                    self.app._focus_entry()
            except Exception:
                pass
        self._moved = False

    def _on_double(self, _e=None):
        self.hide()
        if self.app is not None:
            try:
                self.app.on_mascot_visibility(False)
            except Exception:
                pass

    # -- 그리기 -------------------------------------------------------------
    def _tick(self):
        try:
            now = time.time()
            if now >= self._next_blink:
                self._blink_until = now + 0.13
                self._next_blink = now + random.uniform(2.6, 5.2)
            if self.visible:
                self._redraw(now)
            self._win.after(60, self._tick)
        except Exception:
            pass

    def _redraw(self, now=None):
        try:
            now = time.time() if now is None else now
            c = self.canvas
            c.delete("frame")
            col = self.char.get("color", SOFT_SKY)
            self._draw_bubble(c, now, col)
            bob, dx = self._motion(now)
            bx = self._cx - self.BODY / 2.0 + dx
            by = self._cy - self.BODY / 2.0 + bob
            if self._state == "error":
                by += 3.0
            if not self._draw_vector_body(c, bx, by, col):
                if self._photo is not None:
                    c.create_image(self._cx + dx, self._cy + bob + (3.0 if self._state == "error" else 0.0),
                                   image=self._photo, tags=("frame",))
                else:
                    self._draw_fallback_body(c, bx, by, col)
            self._draw_face_plate(c, bx, by)
            self._draw_face(c, bx, by, now)
            self._draw_extras(c, now, col)
        except Exception:
            pass

    def _motion(self, now):
        st = self._state
        if st == "listening":
            return math.sin(now * math.tau / 1.8) * 2.2, math.sin(now * math.tau / 2.6) * 1.2
        if st == "working":
            return -abs(math.sin(now * math.tau / 0.95)) * 2.8, 0.0
        if st == "done":
            return math.sin(now * math.tau / 1.25) * 3.0, 0.0
        if st == "error":
            return 0.0, 0.0
        return math.sin(now * math.tau / 3.6) * 1.7, 0.0

    def _draw_vector_body(self, c, bx, by, col) -> bool:
        glyph = str(self.char.get("glyph") or "")
        specs = GLYPH_STROKES.get(glyph)
        if not specs:
            return False
        k = self.BODY / 200.0
        deep = self.char.get("deep") or mix_color(col, "#000000", 0.32)
        light = self.char.get("light") or mix_color(col, "#ffffff", 0.65)
        hi = mix_color(light, col, 0.30)

        def sx(x):
            return bx + float(x) * k

        def sy(y):
            return by + float(y) * k

        # 은은한 그림자 (stipple 로 반투명 느낌)
        c.create_oval(self._cx - 34, by + 86 * k + 6, self._cx + 34, by + 86 * k + 18,
                      fill="#050B16", outline="", stipple="gray25", tags=("frame",))
        # 진한 외곽선 → 본색
        for delta, paint in ((14, deep), (0, col)):
            for sp in specs:
                w = (sp["w"] + delta) * k
                if sp["kind"] == "line":
                    pts = []
                    for (x, y) in sp["pts"]:
                        pts.extend((sx(x), sy(y)))
                    c.create_line(*pts, width=max(2, int(round(w))), fill=paint,
                                  capstyle="round", joinstyle="round", tags=("frame",))
                else:
                    cx0, cy0 = sx(sp["c"][0]), sy(sp["c"][1])
                    rr = sp["r"] * k
                    c.create_oval(cx0 - rr, cy0 - rr, cx0 + rr, cy0 + rr, outline=paint,
                                  width=max(2, int(round(w))), fill="", tags=("frame",))
        # 하이라이트
        for sp in specs:
            if sp["kind"] == "line":
                pts = []
                off = -sp["w"] * 0.22
                for (x, y) in sp["pts"]:
                    pts.extend((sx(x + off * 0.6), sy(y + off)))
                c.create_line(*pts, width=max(1, int(round(sp["w"] * 0.22 * k))), fill=hi,
                              capstyle="round", joinstyle="round", tags=("frame",))
            else:
                cx0, cy0 = sx(sp["c"][0]), sy(sp["c"][1])
                rr = (sp["r"] - sp["w"] * 0.24) * k
                c.create_arc(cx0 - rr, cy0 - rr, cx0 + rr, cy0 + rr, start=105, extent=62,
                             style="arc", outline=hi, width=max(1, int(round(sp["w"] * 0.26 * k))),
                             tags=("frame",))
        # 반짝이 점
        for (px, py, pr) in GLYPH_SPOTS.get(glyph, []):
            c.create_oval(sx(px - pr), sy(py - pr), sx(px + pr), sy(py + pr), fill="#FFFFFF",
                          outline="", tags=("frame",))
        return True

    def _draw_face_plate(self, c, bx, by):
        """옅은 얼굴 받침 — PNG 자산과 같은 모양을 Canvas 로 그린다 (어떤 배경에서도 눈·입이 또렷)."""
        face = self.char.get("face") or {}
        el = face.get("eye_l", [0.42, 0.5])
        er = face.get("eye_r", [0.58, 0.5])
        mo = face.get("mouth", [0.5, 0.6])
        rad = float(face.get("eye_rad", 0.036)) * self.BODY
        fx = bx + (el[0] + er[0]) / 2.0 * self.BODY
        ey = by + (el[1] + er[1]) / 2.0 * self.BODY
        my = by + mo[1] * self.BODY
        fcy = (ey + my) / 2.0
        rx = abs(er[0] - el[0]) / 2.0 * self.BODY + rad * 1.45
        ry = abs(my - ey) / 2.0 + rad * 1.75
        # 고리 글자(ㅇ·ㅎ)는 구멍 안에 받침이 들어가도록 살짝 줄인다
        specs = GLYPH_STROKES.get(str(self.char.get("glyph") or "")) or []
        rings = [sp for sp in specs if sp["kind"] == "ring"]
        if rings:
            ring = rings[-1]
            k = self.BODY / 200.0
            rcx = bx + ring["c"][0] * k
            rcy = by + ring["c"][1] * k
            r_hole = max(4.0, (ring["r"] - ring["w"] / 2.0 - 1.5) * k)
            off = abs(fcy - rcy)
            avail = max(2.0, r_hole - off - 1.0)
            f = min(1.0, avail / max(ry, 1.0), (r_hole * 0.95) / max(rx, 1.0))
            rx *= f
            ry *= f
            fx = rcx
        light = self.char.get("light") or mix_color(self.char.get("color", SOFT_SKY), "#ffffff", 0.7)
        c.create_oval(fx - rx, fcy - ry, fx + rx, fcy + ry, fill=light, outline="", tags=("frame",))

    def _draw_fallback_body(self, c, bx, by, col):
        deep = self.char.get("deep", mix_color(col, "#000000", 0.3))
        c.create_polygon(rr_points(bx + 8, by + 8, bx + self.BODY - 8, by + self.BODY - 8, 28),
                         smooth=True, splinesteps=24, fill=col, outline=deep, width=3, tags=("frame",))
        c.create_text(bx + self.BODY / 2, by + self.BODY / 2 - 4, text=self.char.get("glyph", "ㅇ"),
                      fill="#ffffff", font=kfont(28, True), tags=("frame",))

    def _draw_face(self, c, bx, by, now):
        face = self.char.get("face") or {}
        el = face.get("eye_l", [0.42, 0.5])
        er = face.get("eye_r", [0.58, 0.5])
        mo = face.get("mouth", [0.5, 0.6])
        rad = float(face.get("eye_rad", 0.036)) * self.BODY
        ex1, ey1 = bx + el[0] * self.BODY, by + el[1] * self.BODY
        ex2, ey2 = bx + er[0] * self.BODY, by + er[1] * self.BODY
        mx, my = bx + mo[0] * self.BODY, by + mo[1] * self.BODY
        ink = self.INK
        st = self._state
        blinking = now < self._blink_until and st not in ("error",)
        if st == "done":
            for (ex, ey) in ((ex1, ey1), (ex2, ey2)):
                c.create_arc(ex - rad * 1.15, ey - rad * 1.05, ex + rad * 1.15, ey + rad * 1.25,
                             start=20, extent=140, style="arc", outline=ink, width=2, tags=("frame",))
        elif st == "error":
            for (ex, ey) in ((ex1, ey1), (ex2, ey2)):
                c.create_arc(ex - rad, ey - rad * 0.8, ex + rad, ey + rad * 1.1,
                             start=200, extent=140, style="arc", outline=ink, width=2, tags=("frame",))
        elif st == "working":
            for (ex, ey) in ((ex1, ey1), (ex2, ey2)):
                c.create_line(ex - rad * 0.9, ey + rad * 0.15, ex + rad * 0.9, ey - rad * 0.15,
                              fill=ink, width=2, tags=("frame",))
        else:
            r = rad * (1.18 if st == "listening" else 1.0)
            ry = r * (0.12 if blinking else 1.0)
            for (ex, ey) in ((ex1, ey1), (ex2, ey2)):
                c.create_oval(ex - r, ey - ry, ex + r, ey + ry, fill=ink, outline="", tags=("frame",))
                if not blinking and ry > 1.0:
                    c.create_oval(ex - r * 0.42, ey - ry * 0.58, ex + r * 0.08, ey - ry * 0.12,
                                  fill="#ffffff", outline="", tags=("frame",))
        # 입
        if st == "error":
            c.create_arc(mx - rad * 1.35, my - rad * 0.5, mx + rad * 1.35, my + rad * 1.5,
                         start=200, extent=140, style="arc", outline=ink, width=2, tags=("frame",))
        elif st == "working":
            c.create_line(mx - rad * 0.8, my, mx + rad * 0.8, my, fill=ink, width=2, tags=("frame",))
        elif st == "listening":
            c.create_oval(mx - rad * 0.5, my - rad * 0.25, mx + rad * 0.5, my + rad * 0.55,
                          outline=ink, width=2, tags=("frame",))
        elif st == "done":
            c.create_arc(mx - rad * 1.7, my - rad * 1.2, mx + rad * 1.7, my + rad * 1.4,
                         start=15, extent=150, style="arc", outline=ink, width=2, tags=("frame",))
        else:
            c.create_arc(mx - rad * 1.45, my - rad * 1.0, mx + rad * 1.45, my + rad * 1.25,
                         start=20, extent=140, style="arc", outline=ink, width=2, tags=("frame",))

    def _draw_extras(self, c, now, col):
        st = self._state
        if st == "working":
            for i in range(3):
                ph = (now * 2.4 + i * 0.35) % 1.0
                r = 1.6 + 1.2 * math.sin(ph * math.pi)
                dx = self._cx + 40 + i * 9
                dy = self._cy - 50 - ph * 6
                c.create_oval(dx - r, dy - r, dx + r, dy + r, fill=col, outline="", tags=("frame",))
        elif st == "done":
            for i, (dx, dy) in enumerate(((46, -44), (54, -28), (38, -58))):
                r = 1.6 + 1.1 * abs(math.sin(now * 4.0 + i))
                c.create_oval(self._cx + dx - r, self._cy + dy - r, self._cx + dx + r, self._cy + dy + r,
                              fill=col, outline="", tags=("frame",))
        elif st == "listening":
            # 귀 옆에 작은 파동 점 두 개
            for i in range(2):
                ph = (now * 2.0 + i * 0.5) % 1.0
                r = 1.4 + 2.2 * math.sin(ph * math.pi)
                dx = self._cx + 49 + i * 7
                dy = self._cy - 8 - i * 4
                c.create_oval(dx - r, dy - r, dx + r, dy + r, outline=col, width=1.4, tags=("frame",))

    def _draw_bubble(self, c, now, col):
        text = self._bubble_text
        if not text or now >= self._bubble_until:
            return
        lines = []
        for para in text.split("\n"):
            lines.extend(textwrap.wrap(para, width=18) or [""])
        lines = lines[:4]
        fs = 9
        w = min(self.WIN_W - 10, max(120, max((len(x) for x in lines), default=8) * fs * 1.15 + 26))
        line_h = fs + 8
        h = len(lines) * line_h + 14
        bx = (self.WIN_W - w) / 2.0
        by = 4.0
        edge = soft_accent(col)
        c.create_polygon(rr_points(bx, by, bx + w, by + h, 13), smooth=True, splinesteps=24,
                         fill=GLASS, outline=edge, width=2, tags=("frame",))
        # 꼬리
        tip_x = self._cx
        c.create_polygon(tip_x - 7, by + h - 1, tip_x + 7, by + h - 1, tip_x, by + h + 9,
                         fill=GLASS, outline=edge, width=2, tags=("frame",))
        c.create_line(tip_x - 5, by + h + 1, tip_x + 5, by + h + 1, fill=GLASS, width=3, tags=("frame",))
        c.create_text(bx + w / 2.0, by + h / 2.0, text="\n".join(lines), fill=TEXT,
                      font=kfont(fs, True), justify="center", tags=("frame",))


# ---------------------------------------------------------------------------
# 메인 앱 (v2.0 Skydive 스타일 컴팩트 오버레이)
# ---------------------------------------------------------------------------
class WingTapApp:
    COLORS = [
        ("하늘", "#38bdf8"), ("초록", "#22c55e"), ("보라", "#a78bfa"),
        ("핑크", "#f472b6"), ("주황", "#fb923c"), ("노랑", "#facc15"),
    ]
    SPEEDS = [("느리게", 0.6), ("보통", 1.0), ("빠르게", 1.6)]
    ORB_COLORS = {"idle": SOFT_SKY, "listening": SOFT_GREEN, "working": SOFT_AMBER, "done": SOFT_GREEN, "error": SOFT_ROSE}
    MASCOT_STATES = {"idle", "listening", "working", "done", "error"}

    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        for k, v in DEFAULT_CFG.items():
            self.cfg.setdefault(k, v)
        if migrate_config_model(self.cfg):
            save_config(self.cfg)
        self.mem = load_memory()
        self.stop_event = threading.Event()
        self.busy = False
        self._drag = {"x": 0, "y": 0}
        self._ph_active = False
        self._collapsed = False
        self._auto_collapsed = False
        self._show_settings = False
        self._show_memory = False
        self._errored = False
        self._orb_state = "idle"
        self._orb_phase = 0.0
        self._orb_job = True
        self._log_lines = []
        self.history = []
        self._history_idx = -1
        self._window_alive = True

        self.characters = load_characters()
        self.character = get_character(self.cfg.get("character"), self.characters)
        apply_character_to_config(self.cfg, self.character["id"], self.characters)

        self.overlay = Overlay(root)
        self.overlay.set_cursor_style(self.cfg.get("cursor_color"), self.cfg.get("cursor_speed"))
        self._build_ui()
        mascot_pos = self.cfg.get("mascot_pos") or self._default_mascot_pos()
        self.mascot = MascotWindow(root, self, self.character,
                                   visible=bool(self.cfg.get("mascot_visible", True)), pos=mascot_pos)

        self.esc_guard = EscGuard(self._on_esc_triple)
        self.esc_guard.start()

        self._set_orb("idle")
        self._refresh_key_status()
        self._greet()
        self.refresh_memory_view()
        try:
            self.root.after(60, self._orb_tick)
        except Exception:
            pass

    # =====================================================================
    # 1) UI 구성 — 작은 떠 있는 다크 글래스 오버레이 (사이드바 없음)
    # =====================================================================
    def _icon_button(self, parent, text, command):
        lbl = tk.Label(parent, text=text, bg=GLASS, fg=TEXT_DIM, font=kfont(8, True), padx=7, pady=4, cursor="hand2")
        lbl.bind("<Button-1>", lambda e: command())
        lbl.bind("<Enter>", lambda e: lbl.configure(fg=TEXT))
        lbl.bind("<Leave>", lambda e: lbl.configure(fg=TEXT_DIM))
        return lbl

    def _build_ui(self):
        r = self.root
        r.title(APP_NAME)
        r.overrideredirect(True)
        self.W = 536
        self._chroma = Overlay.CHROMA if IS_WIN else GLASS
        r.configure(bg=self._chroma)
        if IS_WIN:
            try:
                r.wm_attributes("-transparentcolor", Overlay.CHROMA)
            except Exception:
                pass
        try:
            r.attributes("-topmost", True)
        except Exception:
            pass
        try:
            r.attributes("-alpha", 0.97)
        except Exception:
            pass

        # 창 위치: 저장된 [x, bottom] 또는 화면 아래 가운데 (작업 표시줄 위)
        sw, sh = r.winfo_screenwidth(), r.winfo_screenheight()
        self._left_x = max(0, (sw - self.W) // 2)
        self._bottom_y = sh - 86
        saved = self.cfg.get("window_pos")
        if isinstance(saved, (list, tuple)) and len(saved) == 2:
            try:
                self._left_x, self._bottom_y = int(saved[0]), int(saved[1])
            except Exception:
                pass
        self._win_h = 0

        self.bg_canvas = tk.Canvas(r, bg=self._chroma, highlightthickness=0, bd=0)
        self.bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)

        self.content = tk.Frame(r, bg=GLASS)
        self.content.place(x=20, y=12, width=self.W - 40)

        # ── 상단 바: orb · 이름 · 모드 · 기억/설정 · 접기 · 닫기 ──
        top = tk.Frame(self.content, bg=GLASS)
        top.pack(fill="x")
        self.topbar = top

        self.orb = tk.Canvas(top, width=26, height=26, bg=GLASS, highlightthickness=0, bd=0)
        self.orb.pack(side="left", padx=(0, 7))
        self.title_lbl = tk.Label(top, text="WingTap", bg=GLASS, fg=TEXT, font=kfont(11, True))
        self.title_lbl.pack(side="left")
        self.mode_badge = tk.Label(top, text="", bg=GLASS_HI, fg=SOFT_SKY, font=kfont(8, True), padx=8, pady=2)
        self.mode_badge.pack(side="left", padx=(9, 0))

        self._close_btn = self._icon_button(top, "×", self.quit)
        self._close_btn.pack(side="right", padx=(2, 0))
        self._min_btn = self._icon_button(top, "–", self.toggle_mini)
        self._min_btn.pack(side="right", padx=(2, 0))
        self.btn_settings = self._icon_button(top, "설정", self.toggle_settings)
        self.btn_settings.pack(side="right", padx=(2, 0))
        self.btn_memory = self._icon_button(top, "기억", self.toggle_memory)
        self.btn_memory.pack(side="right", padx=(2, 0))

        for w in (top, self.orb, self.title_lbl, self.mode_badge):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)
            w.bind("<ButtonRelease-1>", self._drag_end)

        # ── 입력창 (주인공) ──
        self.input_frame = tk.Frame(self.content, bg=GLASS_INPUT, highlightthickness=1,
                                    highlightbackground=GLASS_BORDER, highlightcolor=SOFT_SKY)
        self.input_frame.pack(fill="x", pady=(12, 0))
        self.entry_var = tk.StringVar()
        self.entry = tk.Entry(self.input_frame, textvariable=self.entry_var, bg=GLASS_INPUT, fg=TEXT,
                              insertbackground=SOFT_SKY, relief="flat", bd=0, highlightthickness=0,
                              font=kfont(14, False))
        self.entry.pack(fill="x", padx=15, pady=11)
        self.entry.bind("<Return>", lambda e: self.on_run())
        self.entry.bind("<Up>", lambda e: self._recall_history(-1))
        self.entry.bind("<Down>", lambda e: self._recall_history(1))
        self.entry.bind("<KeyPress>", self._ph_key)
        self.entry.bind("<FocusOut>", lambda e: self._placeholder_on())

        # ── 동작 줄 ──
        row = tk.Frame(self.content, bg=GLASS)
        row.pack(fill="x", pady=(9, 0))
        self.btn_run = RoundedButton(row, "실행", command=self.on_run, fill=SOFT_SKY, hover="#B4EBFF",
                                     fg="#061325", font=kfont(9, True), height=32, padx=17)
        self.btn_run.pack(side="left")
        self.btn_mic = RoundedButton(row, "마이크", command=self.on_mic, fill=GLASS_HI, hover=GLASS_DIM,
                                     fg=TEXT, border=GLASS_BORDER, font=kfont(9, True), height=32, padx=14)
        self.btn_mic.pack(side="left", padx=(7, 0))
        self.btn_stop = RoundedButton(row, "중지", command=self.request_stop, fill=GLASS_HI, hover="#3A2130",
                                      fg=SOFT_ROSE, border=GLASS_BORDER, font=kfont(9, True), height=32, padx=14)
        self.btn_stop.pack(side="left", padx=(7, 0))
        self.status_var = tk.StringVar(value="")
        self.status_lbl = tk.Label(row, textvariable=self.status_var, bg=GLASS, fg=TEXT_FAINT,
                                   font=kfont(8, False), anchor="e")
        self.status_lbl.pack(side="right", fill="x", expand=True, padx=(10, 0))
        self.mini_status_var = self.status_var  # 호환

        # ── 빠른 명령 칩 ──
        self.chips_row = tk.Frame(self.content, bg=GLASS)
        for text in ("유튜브 켜서 영상 틀어줘", "메모장에 숙제 적어줘", "계산기 켜", "볼륨 올려", "스크린샷 찍어줘"):
            chip = make_chip(self.chips_row, text, lambda t=text: self.quick_chip(t),
                             font=kfont(8, False), padx=9, pady=3)
            chip.pack(side="left", padx=(0, 5))

        # ── 명령 기록 — 아래로 가벼게 쌓이고 오래된 줄은 흐려진다 ──
        self.log_frame = tk.Frame(self.content, bg=GLASS)
        self.chat_text = tk.Text(self.log_frame, bg=GLASS, fg=TEXT_DIM, relief="flat", bd=0,
                                 highlightthickness=0, wrap="word", font=kfont(9, False), height=5,
                                 padx=2, pady=2, state="disabled", cursor="arrow")
        self.chat_text.pack(fill="x")

        # ── 인라인 패널들 (기본은 접힘) ──
        self._build_memory_panel()
        self._build_settings_panel()

        self._placeholder_on()
        self._relayout()

    def _build_memory_panel(self):
        self.memory_panel = tk.Frame(self.content, bg=GLASS_HI, highlightthickness=1, highlightbackground=GLASS_BORDER)
        wrap = tk.Frame(self.memory_panel, bg=GLASS_HI)
        wrap.pack(fill="x", padx=12, pady=10)
        head = tk.Frame(wrap, bg=GLASS_HI)
        head.pack(fill="x")
        tk.Label(head, text="기억 & 기록", bg=GLASS_HI, fg=SOFT_SKY, font=kfont(9, True)).pack(side="left")
        tk.Label(head, text="~/.wingtap/memory.json", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(7, False)).pack(side="right")
        self.memory_text = tk.Text(wrap, bg=GLASS_INPUT, fg=TEXT_DIM, relief="flat", bd=0, highlightthickness=0,
                                   wrap="word", font=kfont(8, False), height=8, padx=8, pady=6,
                                   state="disabled", cursor="arrow")
        self.memory_text.pack(fill="x", pady=(7, 7))
        alias_row = tk.Frame(wrap, bg=GLASS_HI)
        alias_row.pack(fill="x")
        tk.Label(alias_row, text="별칭", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(side="left")
        self.alias_name_var = tk.StringVar()
        self.alias_value_var = tk.StringVar()
        tk.Entry(alias_row, textvariable=self.alias_name_var, bg=GLASS_INPUT, fg=TEXT, insertbackground=SOFT_SKY,
                 relief="flat", font=kfont(8, False), width=10).pack(side="left", padx=(6, 4), ipady=4)
        tk.Label(alias_row, text="→", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(side="left")
        tk.Entry(alias_row, textvariable=self.alias_value_var, bg=GLASS_INPUT, fg=TEXT, insertbackground=SOFT_SKY,
                 relief="flat", font=kfont(8, False)).pack(side="left", padx=(4, 6), ipady=4, fill="x", expand=True)
        make_chip(alias_row, "저장", self.add_alias_from_ui, font=kfont(8, True), padx=9, pady=4).pack(side="left")
        btns = tk.Frame(wrap, bg=GLASS_HI)
        btns.pack(fill="x", pady=(8, 0))
        make_chip(btns, "새로고침", self.refresh_memory_view).pack(side="left")
        make_chip(btns, "기억 모두 지우기", self.clear_memory).pack(side="left", padx=(6, 0))
        tk.Label(btns, text="예) 유튜브 → https://www.youtube.com", bg=GLASS_HI, fg=TEXT_FAINT,
                 font=kfont(7, False)).pack(side="right")

    def _build_settings_panel(self):
        self.settings_panel = tk.Frame(self.content, bg=GLASS_HI, highlightthickness=1, highlightbackground=GLASS_BORDER)
        wrap = tk.Frame(self.settings_panel, bg=GLASS_HI)
        wrap.pack(fill="x", padx=12, pady=10)

        def section(text):
            tk.Label(wrap, text=text, bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(anchor="w", pady=(7, 3))

        # 1) 연결 · API 키
        section("연결 · API 키   (Gemini · Groq · OpenRouter · OpenAI)")
        key_row = tk.Frame(wrap, bg=GLASS_HI)
        key_row.pack(fill="x")
        self.key_var = tk.StringVar(value=self.cfg.get("gemini_api_key", ""))
        self.key_entry = tk.Entry(key_row, textvariable=self.key_var, show="•", bg=GLASS_INPUT, fg=TEXT,
                                  insertbackground=SOFT_SKY, relief="flat", font=kfont(9, False),
                                  highlightthickness=1, highlightbackground=GLASS_BORDER, highlightcolor=SOFT_SKY)
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=5, padx=(0, 6))
        make_chip(key_row, "보기", self._toggle_key_visible, font=kfont(8, True), padx=9, pady=5).pack(side="left")
        RoundedButton(key_row, "저장", command=self.save_key_from_settings, fill=SOFT_SKY, hover="#B4EBFF",
                      fg="#061325", height=29, padx=13, font=kfont(8, True)).pack(side="left", padx=(6, 0))

        eng_row = tk.Frame(wrap, bg=GLASS_HI)
        eng_row.pack(fill="x", pady=(7, 0))
        tk.Label(eng_row, text="연결 방식", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(side="left", padx=(0, 6))
        self._engine_chips = {}
        cur_ov = str(self.cfg.get("engine_override", "auto") or "auto")
        for val, label in ENGINE_CHOICES:
            chip = make_chip(eng_row, label, lambda v=val: self._set_engine_override(v),
                             selected=(val.lower() == cur_ov.lower()), accent=SOFT_SKY,
                             font=kfont(8, val.lower() == cur_ov.lower()), padx=9, pady=3)
            chip.pack(side="left", padx=(0, 5))
            self._engine_chips[val] = chip

        self.key_status_lbl = tk.Label(wrap, text="", bg=GLASS_HI, fg=TEXT_DIM, font=kfont(8, False),
                                       justify="left", anchor="w")
        self.key_status_lbl.pack(fill="x", anchor="w", pady=(5, 0))

        model_row = tk.Frame(wrap, bg=GLASS_HI)
        model_row.pack(fill="x", pady=(6, 0))
        tk.Label(model_row, text="Gemini 모델", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(side="left", padx=(0, 6))
        self.model_var = tk.StringVar(value=self.cfg.get("model", DEFAULT_MODEL))
        tk.Entry(model_row, textvariable=self.model_var, bg=GLASS_INPUT, fg=TEXT, insertbackground=SOFT_SKY,
                 relief="flat", font=kfont(8, False), width=19).pack(side="left", ipady=4, padx=(0, 6))
        for m in MODEL_CHOICES:
            short = m.replace("gemini-", "").replace("-flash-lite", " lite").replace("-flash", " flash")
            make_chip(model_row, short, lambda mm=m: self._set_model_preset(mm), font=kfont(7, False),
                      padx=7, pady=4).pack(side="left", padx=(0, 4))

        # 2) 캐릭터 · 성향
        section("캐릭터 · 성향")
        char_row = tk.Frame(wrap, bg=GLASS_HI)
        char_row.pack(fill="x")
        self._char_chips = {}
        for ch in self.characters:
            sel = ch["id"] == self.character["id"]
            chip = make_chip(char_row, f"{ch['name']} {ch['glyph']}", lambda cid=ch["id"]: self.select_character(cid),
                             selected=sel, accent=ch.get("color", SOFT_SKY), font=kfont(8, sel), padx=9, pady=3)
            chip.pack(side="left", padx=(0, 5))
            self._char_chips[ch["id"]] = chip
        char_note = tk.Frame(wrap, bg=GLASS_HI)
        char_note.pack(fill="x", pady=(6, 0))
        self.persona_lbl = tk.Label(char_note, text="", bg=GLASS_HI, fg=TEXT_DIM, font=kfont(8, False),
                                    anchor="w", justify="left")
        self.persona_lbl.pack(side="left", fill="x", expand=True)
        self.mascot_toggle_chip = make_chip(char_note, "캐릭터 숨기기", self.toggle_mascot, font=kfont(8, True),
                                            padx=9, pady=3)
        self.mascot_toggle_chip.pack(side="right")

        # 3) 모드 · 안전
        section("모드 · 안전")
        mode_row = tk.Frame(wrap, bg=GLASS_HI)
        mode_row.pack(fill="x")
        self.mode_var = tk.StringVar(value=self.cfg.get("mode", "auto"))
        self._mode_chips = {}
        for val, label in (("auto", "자동"), ("ai", "AI 모드"), ("macro", "오프라인")):
            chip = make_chip(mode_row, label, lambda v=val: self._set_mode(v),
                             selected=(self.mode_var.get() == val), accent=SOFT_SKY,
                             font=kfont(8, self.mode_var.get() == val), padx=10, pady=3)
            chip.pack(side="left", padx=(0, 5))
            self._mode_chips[val] = chip
        self.confirm_var = tk.BooleanVar(value=bool(self.cfg.get("confirm_mode", False)))
        self.auto_min_var = tk.BooleanVar(value=bool(self.cfg.get("auto_minimize", False)))
        self.confirm_chip = make_chip(mode_row, "확인 모드", self._toggle_confirm, selected=self.confirm_var.get(),
                                      accent=SOFT_AMBER, font=kfont(8, self.confirm_var.get()), padx=9, pady=3)
        self.confirm_chip.pack(side="left", padx=(12, 5))
        self.auto_min_chip = make_chip(mode_row, "실행 중 창 접기", self._toggle_auto_min,
                                       selected=self.auto_min_var.get(), accent=SOFT_AMBER,
                                       font=kfont(8, self.auto_min_var.get()), padx=9, pady=3)
        self.auto_min_chip.pack(side="left")
        tk.Label(wrap, text="확인 모드 = 모든 동작 전 3초 카운트다운 · Esc 3번 연타 = 비상정지",
                 bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(7, False)).pack(anchor="w", pady=(5, 0))

        # 4) AI 커서
        section("AI 커서")
        cur_row = tk.Frame(wrap, bg=GLASS_HI)
        cur_row.pack(fill="x")
        self._color_chips = {}
        cur_color = str(self.cfg.get("cursor_color", CURSOR_GLOW) or CURSOR_GLOW).lower()
        for name, hx in self.COLORS:
            on = cur_color == hx.lower()
            lbl = tk.Label(cur_row, text="●", bg=GLASS_HI, fg=hx if on else mix_color(hx, GLASS, 0.5),
                           font=kfont(11, True), padx=3, pady=1, cursor="hand2")
            lbl.pack(side="left", padx=(0, 2))
            lbl.bind("<Button-1>", lambda e, h=hx: self._set_cursor_color(h))
            self._color_chips[hx] = lbl
        tk.Label(cur_row, text="  속도", bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(8, True)).pack(side="left", padx=(8, 5))
        self._speed_chips = {}
        cur_speed = float(self.cfg.get("cursor_speed", 1.0) or 1.0)
        for name, val in self.SPEEDS:
            on = abs(cur_speed - val) < 0.01
            chip = make_chip(cur_row, name, lambda v=val: self._set_cursor_speed(v), selected=on,
                             accent=SOFT_SKY, font=kfont(8, on), padx=8, pady=2)
            chip.pack(side="left", padx=(0, 4))
            self._speed_chips[val] = chip

        tk.Label(wrap, text="키는 이 컴퓨터의 ~/.wingtap/config.json 에만 저장돼요. (외부로 보내지 않아요)",
                 bg=GLASS_HI, fg=TEXT_FAINT, font=kfont(7, False)).pack(anchor="w", pady=(7, 0))

    # -- 레이아웃 · 글래스 배경 ---------------------------------------------
    def _default_mascot_pos(self):
        sw = self.root.winfo_screenwidth()
        x = self._left_x + self.W + 10
        if x + MascotWindow.WIN_W > sw - 8:
            x = max(8, self._left_x + self.W - MascotWindow.WIN_W - 18)
        y = max(12, self._bottom_y - MascotWindow.WIN_H - 4)
        return [int(x), int(y)]

    def _relayout(self):
        try:
            for w in (self.chips_row, self.log_frame, self.memory_panel, self.settings_panel):
                w.pack_forget()
            if not self._collapsed:
                self.chips_row.pack(fill="x", pady=(8, 0))
                self.log_frame.pack(fill="x", pady=(10, 0))
            if self._show_memory:
                self.memory_panel.pack(fill="x", pady=(10, 0))
            if self._show_settings:
                self.settings_panel.pack(fill="x", pady=(10, 0))
            self.root.update_idletasks()
            reqh = max(56, int(self.content.winfo_reqheight()))
            self.content.place_configure(x=20, y=12, width=self.W - 40, height=reqh)
            h = reqh + 24
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            x = max(0, min(sw - self.W, int(self._left_x)))
            y = max(0, min(sh - h, int(self._bottom_y) - h))
            self._win_h = h
            self.root.geometry(f"{self.W}x{h}+{x}+{y}")
            self._draw_glass(h)
        except Exception:
            pass

    def _draw_glass(self, h=None):
        try:
            c = self.bg_canvas
            W = self.W
            H = int(h or self._win_h or 240)
            c.delete("all")
            # 은은한 하늘빛 림 + 다크 글래스 본체 (둥근 모서리)
            c.create_polygon(rr_points(3, 3, W - 3, H - 3, 23), smooth=True, splinesteps=24,
                             fill="#16273F", outline="#16273F")
            c.create_polygon(rr_points(5, 5, W - 5, H - 5, 21), smooth=True, splinesteps=24,
                             fill=GLASS, outline="#233754")
            c.create_line(30, 9, W - 30, 9, fill="#2B456B")
            c.create_line(30, H - 7, W - 30, H - 7, fill="#172840")
            # 왼쪽 위 작은 포인트 (Skydive 오브와 같은 하늘빛)
            c.create_line(30, H - 7, 78, H - 7, fill="#3B6C99")
        except Exception:
            pass

    # -- 상단 orb (상태 점) --------------------------------------------------
    def _set_orb(self, state):
        self._orb_state = state if state in self.ORB_COLORS else "idle"
        self._draw_orb()

    def _orb_tick(self):
        try:
            if not self._window_alive or not self._orb_job:
                return
            self._orb_phase = (self._orb_phase + 0.075) % 1000.0
            self._draw_orb()
            self.root.after(60, self._orb_tick)
        except Exception:
            pass

    def _draw_orb(self):
        try:
            c = self.orb
            c.delete("all")
            col = self.ORB_COLORS.get(self._orb_state, SOFT_SKY)
            t = self._orb_phase
            if self._orb_state == "working":
                r = 4.6 + 1.0 * abs(math.sin(t * 1.6))
            elif self._orb_state == "listening":
                r = 4.8 + 1.4 * abs(math.sin(t * 2.2))
            elif self._orb_state in ("error", "done"):
                r = 4.8
            else:
                r = 4.4 + 0.7 * math.sin(t * 0.9)
            cx = cy = 13.0
            c.create_oval(cx - 10.5, cy - 10.5, cx + 10.5, cy + 10.5, fill=mix_color(col, GLASS, 0.80), outline="")
            c.create_oval(cx - 7.5, cy - 7.5, cx + 7.5, cy + 7.5, fill=mix_color(col, GLASS, 0.55), outline="")
            c.create_oval(cx - r, cy - r, cx + r, cy + r, fill=col, outline="")
            if self._orb_state == "working":
                for i in range(3):
                    ang = t * 2.0 + i * (math.tau / 3)
                    dx, dy = cx + 9.0 * math.cos(ang), cy + 9.0 * math.sin(ang)
                    c.create_oval(dx - 1.1, dy - 1.1, dx + 1.1, dy + 1.1, fill=col, outline="")
        except Exception:
            pass

    # -- 캐릭터 성향 헬퍼 ---------------------------------------------------
    def _line(self, kind: str, **fmt) -> str:
        try:
            return persona_line(self.character, kind, rng=random, **fmt)
        except Exception:
            return ""

    def _mascot_set(self, state: str, line: str = ""):
        try:
            if self.mascot is not None:
                if line:
                    self.mascot.say(line, mood=state)
                else:
                    self.mascot.set_state(state)
        except Exception:
            pass

    def _mascot_say(self, text: str, mood: str = "idle"):
        try:
            if self.mascot is not None:
                self.mascot.say(text, mood=mood)
        except Exception:
            pass

    def _say(self, kind: str, log: bool = False, speak: bool = True, **fmt) -> str:
        line = self._line(kind, **fmt)
        if speak:
            self._mascot_say(line, mood=kind)
        if log and line:
            self.chat_log(f"{self.character['name']} · {line}", "char")
        return line

    def _greet(self):
        line = self._line("greeting")
        self.chat_log(f"{self.character['name']} · {line}", "char")
        self._mascot_say(line, mood="greeting")
        self.set_status(line)

    def _focus_entry(self):
        try:
            self.root.focus_force()
            self.entry.focus_set()
        except Exception:
            pass

    # -- 창 드래그 이동 -----------------------------------------------------
    def _drag_start(self, e):
        self._drag["x"] = e.x_root - self.root.winfo_x()
        self._drag["y"] = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        try:
            self.root.geometry(f"+{e.x_root - self._drag['x']}+{e.y_root - self._drag['y']}")
        except Exception:
            pass

    def _drag_end(self, _e=None):
        try:
            self._left_x = int(self.root.winfo_x())
            self._bottom_y = int(self.root.winfo_y()) + max(1, int(self.root.winfo_height()))
            self.cfg["window_pos"] = [self._left_x, self._bottom_y]
            save_config(self.cfg)
        except Exception:
            pass

    # -- 패널 토글 ----------------------------------------------------------
    def _restyle_panel_buttons(self):
        try:
            self.btn_settings.configure(fg=SOFT_SKY if self._show_settings else TEXT_DIM)
            self.btn_memory.configure(fg=SOFT_SKY if self._show_memory else TEXT_DIM)
        except Exception:
            pass

    def toggle_settings(self, force=None):
        new = (not self._show_settings) if force is None else bool(force)
        self._show_settings = new
        if new:
            self._show_memory = False
            self._collapsed = False
            self._refresh_key_status()
        self._restyle_panel_buttons()
        self._relayout()

    def toggle_memory(self, force=None):
        new = (not self._show_memory) if force is None else bool(force)
        self._show_memory = new
        if new:
            self._show_settings = False
            self._collapsed = False
            self.refresh_memory_view()
        self._restyle_panel_buttons()
        self._relayout()

    def show_page(self, key: str):
        """옛 3탭 호출 호환: chat→패널 닫기, settings→설정, memory→기억."""
        if key == "settings":
            self.toggle_settings(True)
        elif key == "memory":
            self.toggle_memory(True)
        else:
            self._show_settings = False
            self._show_memory = False
            self._restyle_panel_buttons()
            self._relayout()

    def toggle_mini(self):
        """컴팩트 모드: 입력창만 남긴 슬림 바로 접기/펴기."""
        self._collapsed = not self._collapsed
        if not self._collapsed:
            pass
        else:
            self._show_settings = False
            self._show_memory = False
            self._restyle_panel_buttons()
        try:
            self._min_btn.configure(text="□" if self._collapsed else "–")
        except Exception:
            pass
        self._relayout()

    def _set_collapsed(self, flag: bool):
        flag = bool(flag)
        if self._collapsed == flag:
            return
        self._collapsed = flag
        if flag:
            self._show_settings = False
            self._show_memory = False
            self._restyle_panel_buttons()
        try:
            self._min_btn.configure(text="□" if self._collapsed else "–")
        except Exception:
            pass
        self._relayout()

    # -- 명령 기록 (아래로 흐려지며 쌓임) ----------------------------------
    _LOG_STYLES = {
        "user": (TEXT, True), "char": (SOFT_SKY, False), "bot": (SOFT_SKY, False),
        "step": (TEXT_FAINT, False), "sys": (TEXT_FAINT, False),
        "ok": (SOFT_GREEN, True), "err": (SOFT_ROSE, True), "error": (SOFT_ROSE, True),
    }

    def chat_log(self, text: str, tag: str = "step"):
        line = str(text).rstrip()
        if not line:
            return
        self._log_lines.append((line, tag if tag in self._LOG_STYLES else "step"))
        self._log_lines = self._log_lines[-60:]
        try:
            self.chat_text.configure(state="normal")
            self.chat_text.delete("1.0", "end")
            shown = self._log_lines[-12:]
            n = len(shown)
            for i, (txt, tg) in enumerate(shown):
                age = n - 1 - i
                base, bold = self._LOG_STYLES.get(tg, self._LOG_STYLES["step"])
                if age >= 7:
                    col = mix_color(base, GLASS, 0.72)
                elif age >= 3:
                    col = mix_color(base, GLASS, 0.48)
                else:
                    col = base
                tname = f"age{age}_{tg}"
                self.chat_text.tag_configure(tname, foreground=col, font=kfont(9 if age < 5 else 8, bold))
                self.chat_text.insert("end", txt + "\n", tname)
            self.chat_text.configure(state="disabled")
            self.chat_text.see("end")
        except Exception:
            pass

    def quick_chip(self, text: str):
        if self.busy:
            self.set_status("아직 작업 중이에요 · 중지 후 다시 시도해 주세요")
            return
        self._ph_active = False
        try:
            self.entry.configure(fg=TEXT)
        except Exception:
            pass
        self.entry_var.set(text)
        self.on_run(text)

    def _add_history(self, goal: str):
        goal = goal.strip()
        if not goal:
            return
        self.history = [goal] + [h for h in self.history if h != goal]
        self.history = self.history[:20]
        self._history_idx = -1

    def _recall_history(self, delta: int):
        if not self.history:
            return "break"
        self._history_idx = max(-1, min(len(self.history) - 1, self._history_idx + (1 if delta < 0 else -1)))
        self._ph_active = False
        try:
            self.entry.configure(fg=TEXT)
            self.entry.delete(0, "end")
            if self._history_idx >= 0:
                self.entry.insert(0, self.history[self._history_idx])
            self.entry.icursor("end")
        except Exception:
            pass
        return "break"

    # -- 기억 화면 ----------------------------------------------------------
    def _render_memory(self) -> str:
        mem = self.mem
        rows = [r for r in (mem.get("successes", []) or []) if isinstance(r, dict)]
        rows.sort(key=lambda r: str(r.get("last", "")), reverse=True)
        lines = ["성공해서 기억한 명령", ""]
        if not rows:
            lines.append("  아직 없어요. 명령이 성공하면 여기에 차곡차곡 쌓여요.")
        for r in rows[:30]:
            last = str(r.get("last", "")).replace("T", " ")[:16]
            lines.append(f"  · {r.get('command', '')}   ({r.get('count', 1)}번 · {r.get('mode', 'macro')} · {last})")
        lines += ["", "사용자 별칭"]
        aliases = mem.get("aliases", {}) or {}
        if not aliases:
            lines.append("  아직 없어요. 아래에서 '유튜브 → https://www.youtube.com' 처럼 추가해 보세요.")
        for k, v in aliases.items():
            lines.append(f"  · {k} → {v}")
        lines += ["", "별칭은 오프라인·AI 모드 모두에서 인식되고, 최근 성공 명령은 AI 프롬프트 힌트로 쓰여요."]
        return "\n".join(lines)

    def refresh_memory_view(self):
        try:
            self.mem = load_memory()
            text = self._render_memory()
            self.memory_text.configure(state="normal")
            self.memory_text.delete("1.0", "end")
            self.memory_text.insert("end", text)
            self.memory_text.configure(state="disabled")
        except Exception:
            pass

    def add_alias_from_ui(self):
        try:
            name = self.alias_name_var.get().strip()
            value = self.alias_value_var.get().strip()
        except Exception:
            return
        if not name or not value:
            self.set_status("별칭 이름과 값을 모두 적어 주세요")
            return
        self.mem = load_memory()
        self.mem.setdefault("aliases", {})[name] = value
        save_memory(self.mem)
        self.alias_name_var.set("")
        self.alias_value_var.set("")
        self.refresh_memory_view()
        self.set_status(f"별칭 저장: {name} → {value}")

    def clear_memory(self):
        self.mem = load_memory()
        self.mem["successes"] = []
        save_memory(self.mem)
        self.refresh_memory_view()
        self.set_status("기억한 명령을 비웠어요 (별칭은 유지)")

    def _record_success(self, goal: str, mode: str):
        try:
            self.mem = load_memory()
            remember_success(self.mem, goal, mode)
            save_memory(self.mem)
        except Exception:
            pass
        self.ui(self.refresh_memory_view)

    # -- 설정 핸들러 --------------------------------------------------------
    def _toggle_key_visible(self):
        try:
            cur = self.key_entry.cget("show")
            self.key_entry.configure(show="" if cur else "•")
        except Exception:
            pass

    def _refresh_key_status(self):
        try:
            key = self.cfg.get("gemini_api_key", "").strip()
            ov = str(self.cfg.get("engine_override", "auto") or "auto")
            manual = ov.lower() not in ("", "auto")
            if key:
                engine = engine_for_key(key, ov)
                extra = {
                    "Groq": " · 비전 qwen/qwen3.8-27b · 텍스트 gpt-oss-120b",
                    "OpenRouter": " · gemini-2.5-flash → 무료 qwen3-vl-8b:free 폴백",
                    "OpenAI": f" · {OPENAI_TEXT_MODEL}",
                    "Gemini": f" · {self.cfg.get('model', DEFAULT_MODEL)}",
                }.get(engine, "")
                tag = " · 직접 선택" if manual else " · 자동 감지"
                self.key_status_lbl.configure(
                    text=f"키 저장됨 ({key[:6]}…{key[-4:]}) · 연결 {engine}{tag}{extra}",
                    fg=SOFT_GREEN,
                )
            else:
                self.key_status_lbl.configure(text="저장된 키 없음 · 지금은 0원 오프라인 모드로 동작해요", fg=SOFT_AMBER)
        except Exception:
            pass

    def _set_engine_override(self, val: str):
        val = str(val or "auto")
        if val not in [v for v, _ in ENGINE_CHOICES]:
            val = "auto"
        self.cfg["engine_override"] = val
        save_config(self.cfg)
        for k, chip in getattr(self, "_engine_chips", {}).items():
            style_chip(chip, k == val, accent=SOFT_SKY)
        self._update_badge()
        self._refresh_key_status()
        self.set_status(f"연결 방식: {'자동 감지' if val == 'auto' else val}")

    def _set_model_preset(self, model: str):
        try:
            self.model_var.set(model)
        except Exception:
            pass
        self.save_key_from_settings()

    def save_key_from_settings(self):
        try:
            key = self.key_var.get().strip()
            model = self.model_var.get().strip() or DEFAULT_MODEL
            if is_retired_model(model):
                model = DEFAULT_MODEL
                try:
                    self.model_var.set(model)
                except Exception:
                    pass
            self.cfg["gemini_api_key"] = key
            self.cfg["model"] = model
            save_config(self.cfg)
            self._update_badge()
            self._refresh_key_status()
            ov = str(self.cfg.get("engine_override", "auto") or "auto")
            engine = engine_for_key(key, ov) if key else ""
            if not key:
                self.set_status("키를 지웠어요 · 0원 오프라인 모드로 동작해요")
                self.chat_log("키를 지웠어요 · 이제 오프라인 모드로 동작해요", "step")
            elif ov.lower() == "auto" and engine_for_key(key, "auto") == "Gemini" and not (
                key.startswith("AIza") or key.startswith("AQ.")
            ):
                self.set_status("키 종류를 자동으로 몰라요 · 연결 방식을 직접 골라 주세요")
                self.chat_log("키 종류를 자동으로 몰라요 · 설정에서 연결 방식을 직접 골라 주세요", "err")
            else:
                self.set_status(f"키 저장 완료 · {engine} 연결")
                self.chat_log(f"키 저장 완료 · {engine} 연결 · {self._line('ack')}", "char")
        except Exception:
            pass

    # -- 모드 · 안전 · 커서 설정 -------------------------------------------
    def _set_mode(self, val: str):
        if val not in ("auto", "ai", "macro"):
            return
        try:
            self.mode_var.set(val)
        except Exception:
            pass
        self._on_mode_change()

    def _on_mode_change(self):
        try:
            self.cfg["mode"] = self.mode_var.get()
            save_config(self.cfg)
        except Exception:
            pass
        for k, chip in getattr(self, "_mode_chips", {}).items():
            style_chip(chip, k == self.cfg.get("mode"), accent=SOFT_SKY)
        self._update_badge()

    def _toggle_confirm(self):
        self.confirm_var.set(not bool(self.confirm_var.get()))
        self._on_confirm_toggle()

    def _toggle_auto_min(self):
        self.auto_min_var.set(not bool(self.auto_min_var.get()))
        self._on_confirm_toggle()

    def _on_confirm_toggle(self):
        try:
            self.cfg["confirm_mode"] = bool(self.confirm_var.get())
            self.cfg["auto_minimize"] = bool(self.auto_min_var.get())
            save_config(self.cfg)
            style_chip(self.confirm_chip, self.confirm_var.get(), accent=SOFT_AMBER)
            style_chip(self.auto_min_chip, self.auto_min_var.get(), accent=SOFT_AMBER)
        except Exception:
            pass

    def _set_cursor_color(self, hx: str):
        self.cfg["cursor_color"] = hx
        save_config(self.cfg)
        self.overlay.set_cursor_style(hx, self.cfg.get("cursor_speed", 1.0))
        for k, lbl in getattr(self, "_color_chips", {}).items():
            try:
                lbl.configure(fg=k if k.lower() == hx.lower() else mix_color(k, GLASS, 0.5))
            except Exception:
                pass
        self.set_status("AI 커서 색상을 바꿨어요")

    def _set_cursor_speed(self, val: float):
        self.cfg["cursor_speed"] = float(val)
        save_config(self.cfg)
        self.overlay.set_cursor_style(self.cfg.get("cursor_color"), float(val))
        for k, chip in getattr(self, "_speed_chips", {}).items():
            style_chip(chip, abs(float(k) - float(val)) < 0.01, accent=SOFT_SKY)
        self.set_status(f"AI 커서 속도: {val}x")

    def _on_cursor_setting(self, color=None, speed=None):
        """옛 시그니처 호환 — 인자가 있으면 그대로 적용한다."""
        if color is not None:
            self._set_cursor_color(color)
        if speed is not None:
            self._set_cursor_speed(speed)

    # -- 캐릭터 선택 · 마스코트 --------------------------------------------
    def _restyle_char_chips(self):
        for cid, chip in getattr(self, "_char_chips", {}).items():
            ch = next((c for c in self.characters if c["id"] == cid), None)
            style_chip(chip, cid == self.character["id"], accent=(ch or {}).get("color", SOFT_SKY))
        try:
            self.persona_lbl.configure(text=f"{self.character['name']} · {self.character['persona'].get('tone', '')}")
        except Exception:
            pass
        self._restyle_mascot_chip()

    def _restyle_mascot_chip(self):
        try:
            vis = bool(self.cfg.get("mascot_visible", True))
            self.mascot_toggle_chip.configure(text="캐릭터 숨기기" if vis else "캐릭터 보이기")
        except Exception:
            pass

    def select_character(self, cid: str):
        """설정에서 캐릭터를 바꾸면 얼굴·색·말투·반응이 즉시 그 캐릭터 것으로 바뀐다."""
        char = get_character(cid, self.characters)
        self.character = char
        apply_character_to_config(self.cfg, char["id"], self.characters)
        save_config(self.cfg)
        self._restyle_char_chips()
        self._update_badge()
        if self.mascot is not None:
            self.mascot.set_character(char, greet=False)
        line = self._line("greeting")
        self._mascot_say(line, mood="greeting")
        self.chat_log(f"{char['name']} · {line}", "char")
        self.set_status(f"캐릭터: {char['name']} ({char['glyph']}) · {char['persona'].get('style', '')}")

    def toggle_mascot(self, force=None):
        cur = bool(self.cfg.get("mascot_visible", True))
        new = (not cur) if force is None else bool(force)
        self.cfg["mascot_visible"] = new
        save_config(self.cfg)
        try:
            if self.mascot is not None:
                if new:
                    self.mascot.show()
                else:
                    self.mascot.hide()
        except Exception:
            pass
        self._restyle_mascot_chip()
        if new:
            self._mascot_say(self._line("greeting"), mood="greeting")
        self.set_status("캐릭터를 보여 줘요" if new else "캐릭터를 숨겼어요 (설정에서 다시 켤 수 있어요)")

    def on_mascot_visibility(self, visible: bool):
        self.cfg["mascot_visible"] = bool(visible)
        save_config(self.cfg)
        self._restyle_mascot_chip()

    def on_mascot_moved(self, x, y):
        self.cfg["mascot_pos"] = [int(x), int(y)]
        save_config(self.cfg)

    # -- 입력창 placeholder / history --------------------------------------
    def _placeholder_on(self):
        if not self.entry_var.get() and not self.busy and not getattr(self, "_ph_active", False):
            self.entry.configure(fg=TEXT_FAINT)
            self._ph_active = True
            self.entry_var.set("무엇을 해 줄까요? 예) 유튜브 켜서 영상 틀어줘")

    def _ph_key(self, e=None):
        """placeholder 가 보이는 상태에서 실제로 글자를 치면 placeholder 를 지우고 그 글자부터 입력한다."""
        if not getattr(self, "_ph_active", False):
            return None
        keysym = str(getattr(e, "keysym", "") or "")
        if keysym in ("Up", "Down", "Return", "KP_Enter", "Escape", "Tab", "Shift_L", "Shift_R",
                      "Control_L", "Control_R", "Alt_L", "Alt_R", "Left", "Right", "Home", "End"):
            return None
        self._ph_active = False
        try:
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEXT)
            ch = str(getattr(e, "char", "") or "")
            if ch and ch.isprintable():
                self.entry.insert(0, ch)
                self.entry.icursor("end")
        except Exception:
            pass
        return "break"

    def _ph_clear(self, _e=None):
        if getattr(self, "_ph_active", False):
            self._ph_active = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEXT)

    def _get_goal(self) -> str:
        if getattr(self, "_ph_active", False):
            return ""
        return self.entry_var.get().strip()

    # -- 상태 표시 / 스레드 헬퍼 -------------------------------------------
    def _update_badge(self):
        raw_key = self.cfg.get("gemini_api_key", "").strip()
        key = bool(raw_key)
        ov = str(self.cfg.get("engine_override", "auto") or "auto")
        engine = engine_for_key(raw_key, ov) if key else ""
        mode = self.cfg.get("mode", "auto")
        try:
            mode = self.mode_var.get()
        except Exception:
            pass
        if mode == "macro":
            text, color = "오프라인", SOFT_AMBER
        elif mode == "ai":
            text, color = (f"{engine} AI", SOFT_GREEN) if key else ("AI · 키 필요", SOFT_ROSE)
        else:
            text, color = (f"자동 · {engine}", SOFT_GREEN) if key else ("자동 · 오프라인", SOFT_SKY)
        try:
            self.mode_badge.configure(text=text, fg=color)
        except Exception:
            pass

    def set_status(self, msg: str):
        try:
            self.status_var.set(str(msg)[:46])
        except Exception:
            pass

    def ui(self, fn, *args, **kw):
        def _call():
            try:
                if not getattr(self, "_window_alive", True):
                    return
                fn(*args, **kw)
            except Exception:
                traceback.print_exc()
        try:
            self.root.after(0, _call)
        except Exception:
            pass

    def ui_sync(self, fn, *args, **kw):
        done = threading.Event()
        box = {}

        def _call():
            try:
                box["v"] = fn(*args, **kw)
            except Exception as e:  # noqa
                box["e"] = e
            finally:
                done.set()

        self.root.after(0, _call)
        done.wait(4.0)
        if "e" in box:
            raise box["e"]
        return box.get("v")

    # -- 종료 / 정지 --------------------------------------------------------
    def quit(self):
        self._window_alive = False
        self._orb_job = False
        self.stop_event.set()
        try:
            self.esc_guard.stop()
        except Exception:
            pass
        try:
            self.overlay.hide()
        except Exception:
            pass
        try:
            if self.mascot is not None:
                self.mascot.hide()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_esc_triple(self):
        if self.busy:
            self.ui(self.request_stop, "Esc 3번 연타 · 바로 멈췄어요")

    def request_stop(self, msg="멈췄어요"):
        self.stop_event.set()
        self._set_orb("idle")
        self.set_status(msg)

    # -- 다정한 오류 카드 ---------------------------------------------------
    def _show_friendly(self, err, exc=None, log_context="ui", already_logged=False):
        """실제 원인은 로그에, 화면에는 짧은 한국어 한 줄 카드만 띄운다."""
        if not already_logged:
            if exc is not None:
                log_exception(log_context, exc)
            else:
                log_event(log_context, str(err))
        msg = friendly_error(err)
        self._errored = True
        self._set_orb("error")
        self._mascot_say(self._line("error"), mood="error")
        self.set_status(msg)
        self.chat_log(msg, "err")
        try:
            self.overlay.show_card(msg, SOFT_ROSE)
        except Exception:
            pass
        return msg

    # -- 옛 API 키 다이얼로그 호환: 이제 설정 패널을 펼친다 ----------------
    def open_key_dialog(self):
        self.toggle_settings(True)

    # -- 음성 입력 ----------------------------------------------------------
    def on_mic(self):
        if self.busy:
            self.set_status("아직 작업 중이에요 · 중지 후 다시 말해 주세요")
            return
        if sr is None:
            log_event("mic", "SpeechRecognition unavailable")
            self._show_friendly("mic", None, "mic", True)
            self.stop_event.wait(1.2)
            return
        line = self._say("listening", log=True, speak=False)
        self._mascot_say(line, mood="listening")
        self.set_status(f"{line} 듣는 중…")
        try:
            self.btn_mic.set_enabled(False)
        except Exception:
            pass
        threading.Thread(target=self._listen_worker, daemon=True).start()

    def _listen_worker(self):
        try:
            rec = sr.Recognizer()
            with sr.Microphone() as source:
                rec.adjust_for_ambient_noise(source, duration=0.35)
                audio = rec.listen(source, timeout=6, phrase_time_limit=10)
            text = rec.recognize_google(audio, language="ko-KR")
            self.ui(self._after_listen, text)
        except Exception as e:  # noqa
            log_exception("mic", e)
            self.ui(self._after_listen, None, str(e))

    def _after_listen(self, text, err=None):
        try:
            self.btn_mic.set_enabled(True)
        except Exception:
            pass
        if text:
            if getattr(self, "_ph_active", False):
                self._ph_active = False
            try:
                self.entry.delete(0, "end")
                self.entry.configure(fg=TEXT)
                self.entry.insert(0, text)
            except Exception:
                pass
            self.set_status(f"들었어요 · {text}")
            self.on_run(text)
        else:
            msg = friendly_error("mic_fail")
            self.set_status(msg)
            self.chat_log(msg, "err")
            self._mascot_say(self._line("error"), mood="error")

    # -- 실행 ---------------------------------------------------------------
    def on_run(self, text=None):
        goal = (text if isinstance(text, str) else self._get_goal()).strip()
        if not goal or (getattr(self, "_ph_active", False) and text is None):
            self.set_status("명령을 입력하거나 마이크를 눌러 주세요")
            return
        if self.busy:
            self.set_status("아직 작업 중이에요 · 중지 후 다시 시도해 주세요")
            return
        self.busy = True
        self._errored = False
        self.stop_event.clear()
        if getattr(self, "_ph_active", False):
            self._ph_active = False
        try:
            self.entry.delete(0, "end")
            self.entry.configure(fg=TEXT)
        except Exception:
            pass
        try:
            self.btn_run.set_enabled(False)
        except Exception:
            pass
        self._add_history(goal)
        self.chat_log(f"시온 · {goal}", "user")
        ack = self._line("ack")
        self._mascot_say(ack, mood="working")
        self._set_orb("working")
        self.set_status(f"{self.character['name']} · {ack}")
        if self.cfg.get("auto_minimize") and not self._collapsed:
            self._auto_collapsed = True
            self._set_collapsed(True)
        threading.Thread(target=self._worker, args=(goal,), daemon=True).start()

    def _worker(self, goal: str):
        ok = False
        try:
            mode = self.mode_var.get()
            key = self.cfg.get("gemini_api_key", "").strip()
            self.ui(self._mascot_set, "working")
            self.ui(self._set_orb, "working")
            if mode == "macro" or (mode == "auto" and not key):
                ok = self._run_macro(goal)
            elif not key:
                log_event("no_key", f"goal={goal}")
                self.ui(self._show_friendly, "no_key", None, "no_key", True)
                self.stop_event.wait(2.0)
            else:
                ok = self._run_ai(goal, key)
        except pyautogui.FailSafeException:  # type: ignore[union-attr]
            log_exception("failsafe", RuntimeError("pyautogui FAILSAFE - mouse moved to screen corner"))
            self.ui(self._show_friendly, "failsafe", None, "failsafe", True)
            self.stop_event.wait(1.6)
        except Exception as e:  # noqa
            log_exception("worker", e)
            self.ui(self._show_friendly, friendly_error(e), None, "worker", True)
            self.stop_event.wait(2.4)
        finally:
            self.ui(self._finish, bool(ok))

    def _finish(self, ok=False):
        self.busy = False
        self.stop_event.clear()
        try:
            self.overlay.hide()
            self.btn_run.set_enabled(True)
        except Exception:
            pass
        if self._auto_collapsed:
            self._auto_collapsed = False
            self._set_collapsed(False)
        if ok:
            line = self._line("done")
            self._set_orb("done")
            self._mascot_say(line, mood="done")
            self.chat_log(f"{self.character['name']} · {line}", "ok")
            self.set_status(line)
        elif not self._errored:
            self._set_orb("idle")
            self._mascot_set("idle")
            self.set_status("멈췄어요 · 다시 말해 주면 이어서 할게요")
        else:
            try:
                self.root.after(3200, lambda: None if self.busy else self._set_orb("idle"))
            except Exception:
                pass
        self._errored = False
        self._placeholder_on()

    # -- 공통: 카운트다운 --------------------------------------------------
    def _countdown(self, seconds: int, message: str) -> bool:
        """초 동안 카운트다운. 도중에 중지되면 False."""
        for n in range(int(seconds), 0, -1):
            self.ui(self.overlay.show_countdown, n, message)
            if self.stop_event.wait(1.0):
                return False
        return True

    # -- 공통: 텍스트 붙여넣기 (한글 입력용) --------------------------------
    def paste_text(self, text: str):
        text = "" if text is None else str(text)
        if not text:
            return

        def _clip():
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update()

        self.ui_sync(_clip)
        time.sleep(0.15)
        pyautogui.hotkey("command" if IS_MAC else "ctrl", "v")

    # -- 공통: 동작 실행 ----------------------------------------------------
    def do_action(self, act: dict, sw: int, sh: int) -> str:
        a = str(act.get("action", "")).strip().lower()
        a = {
            "left_click": "click", "single_click": "click", "rightclick": "right_click", "right": "right_click",
            "doubleclick": "double_click", "double": "double_click", "write": "type", "input": "type",
            "press": "hotkey", "keypress": "hotkey", "key": "hotkey", "sleep": "wait",
            "drag_to": "drag", "dragto": "drag", "mouse_move": "move", "mousemove": "move", "hover": "move",
        }.get(a, a)

        if a in ("click", "double_click", "right_click"):
            px, py = norm_to_screen(act.get("x", 500), act.get("y", 500), sw, sh)
            pyautogui.moveTo(px, py, duration=0.35)
            if a == "click":
                pyautogui.click(px, py)
                return f"({px}, {py}) 클릭"
            if a == "double_click":
                pyautogui.doubleClick(px, py, interval=0.12)
                return f"({px}, {py}) 더블클릭"
            pyautogui.rightClick(px, py)
            return f"({px}, {py}) 오른쪽 클릭"
        if a == "drag":
            sx, sy = norm_to_screen(act.get("x", 500), act.get("y", 500), sw, sh)
            ex, ey = norm_to_screen(act.get("x2", act.get("x", 500)), act.get("y2", act.get("y", 500)), sw, sh)
            pyautogui.moveTo(sx, sy, duration=0.3)
            pyautogui.dragTo(ex, ey, duration=0.45, button="left")
            return f"({sx}, {sy}) → ({ex}, {ey}) 드래그"
        if a == "move":
            px, py = norm_to_screen(act.get("x", 500), act.get("y", 500), sw, sh)
            pyautogui.moveTo(px, py, duration=0.35)
            return f"({px}, {py})로 마우스 이동"
        if a == "type":
            txt = str(act.get("text", ""))
            self.paste_text(txt)
            short = txt.replace("\n", " ")[:28]
            return f"'{short}' 입력"
        if a == "hotkey":
            keys = normalize_hotkey(act.get("keys") or act.get("text") or "")
            if keys:
                pyautogui.hotkey(*keys)
                return "단축키 " + "+".join(keys)
            return "단축키 없음"
        if a == "scroll":
            amt = int(float(act.get("amount", 3) or 3))
            pyautogui.scroll(max(-30, min(30, amt)))
            return f"스크롤 {amt:+d}"
        if a == "wait":
            sec = float(act.get("amount", 1) or 1)
            self.stop_event.wait(max(0.2, min(5.0, sec)))
            return f"{sec:.1f}초 대기"
        return "알 수 없는 동작"

    # -- (1) AI 모드 (Gemini · Groq · OpenRouter · OpenAI — 자동/직접 선택) --
    def _run_ai(self, goal: str, api_key: str) -> bool:
        model = (self.cfg.get("model") or DEFAULT_MODEL).strip()
        override = str(self.cfg.get("engine_override", "auto") or "auto")
        engine = engine_for_key(api_key, override)
        history = []
        max_steps = MAX_AI_STEPS
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        # 로컬 기억: 최근 성공 명령·별칭 힌트를 프롬프트에 넣는다.
        hint = memory_prompt_hint(self.mem)
        resolved = resolve_alias(self.mem, goal)
        if resolved and norm_command(resolved) != norm_command(goal):
            hint = (hint + "\n" if hint else "") + f'사용자 별칭 해석: "{goal}" → "{resolved}"'

        completed = False
        for step in range(1, max_steps + 1):
            if self.stop_event.is_set():
                return False
            self.ui(self.set_status, f"화면 보는 중 · {step}/{max_steps}")
            try:
                png, sw, sh = capture_screen(max_w=1280)
            except Exception as e:  # noqa
                log_exception("capture_screen", e)
                self.ui(self._show_friendly, "default", None, "capture_screen", True)
                self.stop_event.wait(2.0)
                return False

            self.ui(self.set_status, f"{self._line('thinking')} · {engine} {step}/{max_steps}")
            prompt = build_prompt(goal, history, step, max_steps, sw, sh, hint)
            raw = ask_ai(api_key, model, prompt, png, engine=override)
            act = parse_action_json(raw)

            action = str(act.get("action", "done")).strip().lower()
            action = {
                "left_click": "click", "single_click": "click", "rightclick": "right_click", "right": "right_click",
                "doubleclick": "double_click", "double": "double_click", "write": "type", "input": "type",
                "press": "hotkey", "keypress": "hotkey", "key": "hotkey", "sleep": "wait",
                "drag_to": "drag", "dragto": "drag", "mouse_move": "move", "mousemove": "move", "hover": "move",
            }.get(action, action)
            thought = str(act.get("thought") or "")
            message = str(act.get("message") or thought or "").strip()
            done_flag = bool(act.get("done"))
            sensitive = bool(act.get("sensitive")) or is_sensitive_text(thought + " " + message + " " + action)

            if action == "done" or done_flag:
                final_msg = message or self._line("done")
                completed = True
                self.ui(self.overlay.show_annotation, sw // 2, int(sh * 0.42), final_msg, SOFT_SKY)
                self.ui(self.set_status, final_msg)
                self.ui(self.chat_log, f"{final_msg}  ({len(history)}단계 실행)", "ok")
                self.stop_event.wait(1.6)
                break

            px, py, ex, ey = None, None, None, None
            if action in ("click", "double_click", "right_click", "drag", "move"):
                px, py = norm_to_screen(act.get("x", 500), act.get("y", 500), sw, sh)
            if action == "drag":
                ex, ey = norm_to_screen(act.get("x2", act.get("x", 500)), act.get("y2", act.get("y", 500)), sw, sh)
            if px is None:
                try:
                    mx, my = pyautogui.position()
                    px, py = int(mx), int(my)
                except Exception:
                    px, py = sw // 2, sh // 2

            default_msg = {
                "click": "여기를 누를게요!",
                "double_click": "여기를 두 번 누를게요!",
                "right_click": "여기를 오른쪽 클릭할게요!",
                "drag": "여기에서 저기까지 끌어다 놓을게요!",
                "move": "여기로 마우스를 옮길게요!",
                "type": "여기에 입력할게요!",
                "hotkey": "단축키를 보낼게요!",
                "scroll": "화면을 스크롤할게요!",
                "wait": "잠깐 기다릴게요...",
            }.get(action, "다음 동작을 할게요!")
            bubble = message or persona_bubble(self.character, action, rng=random) or default_msg
            color = AMBER if sensitive else GREEN

            self.ui(self.overlay.show_annotation, px, py, bubble, color, action, ex, ey)
            # 사용자가 AI 커서·동그라미·말풍선을 볼 시간 (Esc/중지로 언제든 취소 가능)
            if self.stop_event.wait(1.15):
                return False

            if sensitive or self.confirm_var.get():
                tip = "민감한 동작이에요 · 3초 뒤 실행할게요 (중지로 취소)" if sensitive else "확인 모드 · 3초 뒤 실행할게요"
                self.ui(self.set_status, tip)
                if not self._countdown(3, tip):
                    return False

            self.ui(self.overlay.hide)
            self.stop_event.wait(0.08)

            desc = self.do_action(act, sw, sh)
            history.append(f"{step}. [{bubble}] → {desc}")
            self.ui(self.set_status, f"{step}단계 · {desc}")
            self.ui(self.chat_log, f"{step}단계 · {desc}", "step")
            self.stop_event.wait(0.5)
        else:
            log_event("max_steps", f"goal={goal} steps={max_steps}")
            self.ui(self._show_friendly, "max_steps", None, "max_steps", True)
            self.stop_event.wait(2.0)

        if completed:
            self._record_success(goal, "ai")
            return True
        return False

    # -- (2) 오프라인 매크로 모드 -------------------------------------------
    def _run_macro(self, goal: str) -> bool:
        parts = split_compound(goal)
        if not parts:
            return False
        # 정확히 사용자 별칭 이름이면 별칭 값(URL 또는 명령)으로 바꾼다.
        aliases = self.mem.get("aliases", {}) or {}
        for name, value in aliases.items():
            if norm_command(name) == norm_command(goal):
                value = str(value)
                parts = [value] if value.startswith("http") else split_compound(value)
                break

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        px = int(sw * 0.5)
        py = int(sh * 0.42)

        all_ok = True
        for idx, part in enumerate(parts):
            if self.stop_event.is_set():
                return False
            if part.startswith("http"):
                url = part
                plan = {
                    "bubble": "별칭으로 사이트를 열게요",
                    "sensitive": False,
                    "done": "열었어요",
                    "run": lambda u=url: (webbrowser.open(u), "별칭 사이트를 열었어요")[1],
                }
            else:
                plan = self.macro_plan(part)
            if plan is None:
                all_ok = False
                self._errored = True
                log_event("macro_unknown", f"part={part}")
                msg = friendly_error("unknown")
                self.ui(self.chat_log, f"'{part}' · {msg}", "err")
                self.ui(self.overlay.show_card, msg, SOFT_SKY)
                self.ui(self._mascot_say, self._line("error"), "error")
                self.ui(self.set_status, msg)
                self.stop_event.wait(1.8)
                continue

            sensitive = bool(plan.get("sensitive"))
            color = AMBER if sensitive else GREEN
            bubble = plan.get("bubble", "실행할게요")
            self.ui(self.chat_log, f"({idx + 1}/{len(parts)}) {bubble}", "step")
            self.ui(self.overlay.show_annotation, px, py, bubble, color)
            if self.stop_event.wait(1.05):
                return False
            if sensitive or self.confirm_var.get():
                tip = "민감한 동작이에요 · 3초 뒤 실행할게요 (중지로 취소)" if sensitive else "확인 모드 · 3초 뒤 실행할게요"
                if not self._countdown(3, tip):
                    return False
            self.ui(self.overlay.hide)
            self.stop_event.wait(0.08)

            try:
                result = plan["run"]()
            except Exception as e:  # noqa
                log_exception("macro_run", e)
                all_ok = False
                self.ui(self._show_friendly, friendly_error(e), None, "macro_run", True)
                self.stop_event.wait(2.0)
                continue
            done_msg = result or plan.get("done", "완료")
            self.ui(self.overlay.show_annotation, px, py, done_msg, SOFT_SKY)
            self.ui(self.set_status, done_msg)
            self.ui(self.chat_log, done_msg, "ok")
            self.stop_event.wait(1.2)

        if all_ok:
            self._record_success(goal, "macro")
        return all_ok

    def macro_plan(self, goal: str):
        """한국어 명령 → {'bubble', 'run', 'done', 'sensitive'} 또는 None."""
        t = re.sub(r"\s+", " ", goal).strip()
        low = t.lower()

        # 1) 시간
        if re.search(r"(몇\s*시|지금\s*시간|현재\s*시간|오늘\s*며칠|무슨\s*요일)", t):
            now = datetime.now()
            days = "월화수목금토일"[now.weekday()]
            msg = f"지금은 {now.month}월 {now.day}일 {days}요일, {now.hour}시 {now.minute}분이에요!"
            return {"bubble": "시계를 볼게요! 🕒", "run": lambda: msg, "done": msg, "sensitive": False}

        # 2) 메모장에 글쓰기 (열고 입력)
        if re.search(r"(메모장|노트패드|notepad)", t) and re.search(r"(써|적어|입력|타이핑|작성)", t):
            content = None
            qm = re.search(r"[\"“'‘](.+?)[\"”'’]", t)
            if qm:
                content = qm.group(1)
            else:
                cm = re.search(
                    r"메모장(?:에다가|에다|에|으로)?\s*(.+?)\s*(?:라고|이라고)?\s*(?:써|적어|입력|타이핑|작성)\s*(?:줘|해|놓아|놔)?$",
                    t,
                )
                if cm:
                    content = cm.group(1).strip()

            def _do_notepad():
                open_app("notepad")
                stop = self.stop_event.wait(1.4)
                if stop:
                    return "중지했어요."
                self.paste_text(content or "")
                return f"메모장에 '{content}' 입력 완료!"

            bubble = "메모장을 열고 적을게요! 📝" if content else "메모장을 열게요!"
            return {"bubble": bubble, "run": _do_notepad, "done": "메모장에 적었어요!", "sensitive": False}

        # 3) 앱 실행
        app_defs = [
            (r"(메모장|노트패드|notepad)", "notepad", "메모장", GREEN),
            (r"(계산기|calculator|\bcalc\b)", "calc", "계산기", GREEN),
            (r"(크롬|chrome|웹\s*브라우저|브라우저)", "chrome", "크롬", GREEN),
            (r"(파일\s*탐색기|탐색기|내\s*컴퓨터|폴더|finder)", "explorer", "파일 탐색기", GREEN),
            (r"(설정|세팅|제어판)", "settings", "설정", GREEN),
        ]
        has_open_verb = re.search(r"(열어|켜|실행|띄워|시작|보여)", t) is not None
        for pattern, kind, name, color in app_defs:
            if re.search(pattern, low) or re.search(pattern, t):
                if has_open_verb or re.fullmatch(pattern + r"\s*(줘|해줘)?", low):
                    def _do_open(k=kind, n=name):
                        open_app(k)
                        return f"{n}{josa(n, '을/를')} 열었어요!"
                    return {
                        "bubble": f"{name}{josa(name, '을/를')} 열게요! 🚀",
                        "run": _do_open,
                        "done": f"{name}{josa(name, '을/를')} 열었어요!",
                        "sensitive": False,
                    }

        # 4) 유튜브 / 구글 / 네이버 검색
        if re.search(r"(유튜브|youtube)", low) and re.search(r"(검색|찾아|틀어|들려|보여|재생|켜|열어)", t):
            q = extract_query(t, r"(유튜브|youtube)\s*(에서|로|에)?")
            url = "https://www.youtube.com/results?search_query=" + quote(q) if q else "https://www.youtube.com"
            label = f"유튜브에서 '{q}'{josa(q, '을/를')} 검색할게요! 🔎" if q else "유튜브를 열게요! 🔴"
            done = f"유튜브에서 '{q}' 검색 결과를 열었어요!" if q else "유튜브를 열었어요!"
            return {"bubble": label, "run": lambda: (webbrowser.open(url), done)[1], "done": done, "sensitive": False}

        engine = None
        if re.search(r"(구글|google)", low):
            engine = ("구글", "https://www.google.com/search?q=", "https://www.google.com", r"(구글|google)\s*(에서|로|에)?")
        elif re.search(r"(네이버|naver)", low):
            engine = ("네이버", "https://search.naver.com/search.naver?query=", "https://www.naver.com", r"(네이버|naver)\s*(에서|로|에)?")
        if engine and re.search(r"(검색|찾아|켜|열어|보여)", t):
            name, base, home, pat = engine
            q = extract_query(t, pat)
            url = (base + quote(q)) if q else home
            label = f"{name}에서 '{q}'{josa(q, '을/를')} 검색할게요! 🔎" if q else f"{name}{josa(name, '을/를')} 열게요!"
            done = f"{name}에서 '{q}' 검색 결과를 열었어요!" if q else f"{name}{josa(name, '을/를')} 열었어요!"
            return {"bubble": label, "run": lambda u=url, d=done: (webbrowser.open(u), d)[1], "done": done, "sensitive": False}

        # 5) 볼륨
        if re.search(r"(볼륨|소리|음량)", t):
            if re.search(r"(음소거|뮤트|mute|꺼|끄)", t):
                return {"bubble": "소리를 음소거할게요! 🔇", "run": lambda: (adjust_volume(mute=True), "음소거 완료!")[1],
                        "done": "음소거 완료!", "sensitive": False}
            if re.search(r"(올려|키워|높여|크게|업)", t):
                return {"bubble": "볼륨을 키울게요! 🔊", "run": lambda: (adjust_volume(10), "볼륨 올림!")[1],
                        "done": "볼륨을 키웠어요!", "sensitive": False}
            if re.search(r"(내려|줄여|낮춰|작게|다운)", t):
                return {"bubble": "볼륨을 줄일게요! 🔉", "run": lambda: (adjust_volume(-10), "볼륨 내림!")[1],
                        "done": "볼륨을 줄였어요!", "sensitive": False}

        # 6) 스크린샷
        if re.search(r"(스크린샷|화면\s*캡처|캡처|화면\s*찍)", t):
            def _shot():
                p = take_screenshot()
                return f"스크린샷 저장 완료! {p}"
            return {"bubble": "스크린샷을 찍을게요! 📸", "run": _shot, "done": "스크린샷 저장 완료!", "sensitive": False}

        # 7) 창 전환 / 바탕화면 보기 / 창 닫기
        if re.search(r"(창\s*전환|다음\s*창|창\s*바꿔|alt\s*tab|다른\s*창)", low):
            def _switch():
                if IS_MAC:
                    subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 48 using command down'], check=False)
                else:
                    pyautogui.hotkey("alt", "tab")
                return "다음 창으로 전환했어요!"
            return {"bubble": "다음 창으로 바꿀게요! 🔁", "run": _switch, "done": "창을 전환했어요!", "sensitive": False}

        if re.search(r"(바탕\s*화면\s*보기|바탕\s*화면으로|모든\s*창\s*최소화|창\s*다\s*숨겨)", t):
            def _desktop():
                if IS_MAC:
                    subprocess.run(["osascript", "-e", 'tell application "System Events" to key code 103 using command down'], check=False)
                else:
                    pyautogui.hotkey("win", "d")
                return "바탕화면을 보여줄게요!"
            return {"bubble": "모든 창을 숨기고 바탕화면을 볼게요! 🖥️", "run": _desktop, "done": "바탕화면을 보여줬어요!", "sensitive": False}

        if re.search(r"(창\s*닫아|창\s*닫|닫아\s*줘|꺼\s*줘|닫기)", t) and not re.search(r"(다크\s*모드|볼륨|소리)", t):
            def _close():
                if IS_MAC:
                    pyautogui.hotkey("command", "w")
                else:
                    pyautogui.hotkey("alt", "f4")
                return "창을 닫았어요!"
            return {"bubble": "맨 앞 창을 닫을게요! 🪟", "run": _close, "done": "창을 닫았어요!", "sensitive": True}

        # 8) 키보드 단축키
        key_cmds = [
            (r"(엔터|엔터\s*키|줄\s*바꿈)", ["enter"], "엔터! ⏎"),
            (r"(복사)", ["ctrl", "c"], "복사할게요! 📋"),
            (r"(붙여\s*넣|붙여넣)", ["ctrl", "v"], "붙여넣을게요! 📋"),
            (r"(전체\s*선택|모두\s*선택|전부\s*선택)", ["ctrl", "a"], "전체 선택할게요!"),
            (r"(저장해|저장\s*줘|저장\s*해)", ["ctrl", "s"], "저장할게요! 💾"),
            (r"(뒤로\s*가기|뒤로\s*가)", ["alt", "left"], "뒤로 갈게요! ⬅️"),
            (r"(앞으로\s*가기|다음\s*페이지)", ["alt", "right"], "앞으로 갈게요! ➡️"),
            (r"(새로고침|리프레시)", ["ctrl", "r"], "새로고침할게요! 🔄"),
            (r"(주소창)", ["ctrl", "l"], "주소창을 열게요! 🌐"),
        ]
        for pattern, keys, label in key_cmds:
            if re.search(pattern, t):
                def _key(k=keys):
                    ks = normalize_hotkey(k)
                    pyautogui.hotkey(*ks)
                    return f"{'+'.join(ks)} 실행!"
                return {"bubble": label, "run": _key, "done": "눌렀어요!", "sensitive": False}

        # 9) 일반 타이핑
        tm = re.search(r"(?:타이핑|입력)\s*(?:해\s*줘|해)?\s*[:\-]?\s*(.+)$", t)
        if tm and not re.search(r"(메모장|노트패드)", t):
            payload = tm.group(1).strip().strip("'\"“”‘’")
            if payload:
                qm = re.search(r"[\"“'‘](.+?)[\"”'’]", t)
                if qm:
                    payload = qm.group(1)

                def _type(p=payload):
                    self.paste_text(p)
                    return f"'{p[:26]}' 입력 완료!"
                return {"bubble": "지금 커서 자리에 입력할게요! ⌨️", "run": _type, "done": "입력 완료!", "sensitive": False}

        return None


# ---------------------------------------------------------------------------
# 진입점
# ---------------------------------------------------------------------------
def main() -> int:
    if tk is None:
        print(f"[{APP_NAME}] tkinter가 없어서 창을 열 수 없어요. 파이썬 공식 설치본(Windows/macOS)에는 기본 포함되어 있어요.")
        return 1

    missing = []
    if pyautogui is None:
        missing.append("pyautogui")
    if mss is None:
        missing.append("mss")
    if Image is None:
        missing.append("Pillow")
    if missing:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror(
            f"{APP_NAME} - 패키지 설치 필요",
            "아래 패키지가 아직 설치되지 않았어요:\n  " + ", ".join(missing) +
            "\n\n윈도우: run_windows.bat 을 더블클릭하면 자동으로 설치돼요.\n"
            "직접 설치: pip install -r requirements.txt",
        )
        return 1

    root = tk.Tk()
    app = WingTapApp(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        app.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
