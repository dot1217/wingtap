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


def _openai_compat_config(api_key: str) -> dict:
    """OpenAI 호환 엔진별 URL·모델 목록(폴백 포함)·추가 헤더를 돌려준다."""
    engine = api_engine(api_key)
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
                      model: str | None = None, json_mode: bool | None = None) -> str:
    """Groq · OpenRouter · OpenAI 공통 Chat Completions 호출. 실패(종료 모델·한도)하면 다음 모델로 폴백."""
    cfg = _openai_compat_config(api_key)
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


def ask_ai(api_key: str, model: str, prompt: str, image_png: bytes | None = None, timeout: int = 90) -> str:
    """API 키 접두사로 엔진을 자동 선택: gsk_ → Groq, sk-or- → OpenRouter, sk- → OpenAI, 그 외 → Gemini."""
    if is_openai_compat_key(api_key):
        return ask_openai_compat(api_key, prompt, image_png=image_png, timeout=timeout)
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

    def _wrap(self, msg: str, width: int = 34):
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

    def _draw_bubble(self, lines, bx, by, color, fs=15):
        w, h = self._bubble_size(lines, fs)
        bx = max(10, min(self.sw - w - 10, bx))
        by = max(10, min(self.sh - h - 10, by))
        self._rounded_rect(bx, by, bx + w, by + h, 16, fill="#0f172a", outline=color, width=3)
        self.canvas.create_text(
            bx + w / 2, by + h / 2, text="\n".join(lines), fill="#ffffff",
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

        lines = self._wrap(message or "여기를 누를게요!")
        w, h = self._bubble_size(lines)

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
        bx, by, w, h = self._draw_bubble(lines, bx, by, color)

        # 말풍선 꼬리 (동그라미 쪽을 가리키는 삼각형)
        tx = bx + w / 2
        if by + h <= y:  # 말풍선이 위에 있음
            tip_y = by + h
            self.canvas.create_polygon(tx - 11, tip_y - 2, tx + 11, tip_y - 2, x, y - r - 4,
                                       fill="#0f172a", outline=color, width=2)
        else:  # 말풍선이 아래에 있음
            tip_y = by
            self.canvas.create_polygon(tx - 11, tip_y + 2, tx + 11, tip_y + 2, x, y + r + 4,
                                       fill="#0f172a", outline=color, width=2)
        self.canvas.tag_raise("current")
        # 꼬리가 글자를 덮지 않도록 말풍선 다시 그림
        self._rounded_rect(bx, by, bx + w, by + h, 16, fill="#0f172a", outline=color, width=3)
        self.canvas.create_text(bx + w / 2, by + h / 2, text="\n".join(lines), fill="#ffffff",
                                font=kfont(15, True), justify="center")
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
        """동그라미 없이 화면 가운데 안내 카드만 띄운다."""
        self.clear()
        lines = self._wrap(message, 40)
        w, h = self._bubble_size(lines, 16)
        cx, cy = self.sw // 2, int(self.sh * 0.42)
        self._draw_bubble(lines, cx - w // 2, cy - h // 2, color, 16)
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
# 메인 앱
# ---------------------------------------------------------------------------
class WingTapApp:
    COLORS = [
        ("하늘", "#38bdf8"), ("초록", "#22c55e"), ("보라", "#a78bfa"),
        ("핑크", "#f472b6"), ("주황", "#fb923c"), ("노랑", "#facc15"),
    ]
    SPEEDS = [("느리게", 0.6), ("보통", 1.0), ("빠르게", 1.6)]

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
        self._mini_drag = {"x": 0, "y": 0}
        self._ph_active = False
        self._mini_visible = False
        self.history = []
        self.current_page = "chat"
        self.pages = {}
        self.tab_btns = {}

        self.overlay = Overlay(root)
        self.overlay.set_cursor_style(self.cfg.get("cursor_color"), self.cfg.get("cursor_speed"))
        self._build_ui()
        self._build_mini_bar()

        self.esc_guard = EscGuard(self._on_esc_triple)
        self.esc_guard.start()

        self.set_status("준비 완료! 무엇을 해 줄까요? · Esc 3번 연타 = 비상정지")
        self.refresh_memory_view()

    # -- UI (Muse 스타일: 왼쪽 사이드바 + 오른쪽 3탭) -------------------------
    def _build_ui(self):
        r = self.root
        r.title(APP_NAME)
        r.overrideredirect(True)
        r.configure(bg=PANEL)
        W, H = 1000, 640
        sx = max(0, (r.winfo_screenwidth() - W) // 2)
        sy = max(0, (r.winfo_screenheight() - H) // 2)
        r.geometry(f"{W}x{H}+{sx}+{sy}")

        outer = tk.Frame(r, bg=SKY)
        outer.pack(fill="both", expand=True)
        body = tk.Frame(outer, bg=PANEL)
        body.pack(fill="both", expand=True, padx=2, pady=2)
        body.pack_propagate(False)

        # ---------------- 왼쪽 사이드바 ----------------
        self.sidebar = tk.Frame(body, bg="#0d1626", width=232)
        self.sidebar.pack(side="left", fill="y")
        self.sidebar.pack_propagate(False)

        brand = tk.Frame(self.sidebar, bg="#0d1626")
        brand.pack(fill="x", padx=14, pady=(14, 4))
        self.logo = tk.Label(brand, text="🪽 WingTap", bg="#0d1626", fg=SKY, font=kfont(15, True))
        self.logo.pack(side="left")
        close_btn = tk.Label(brand, text="✕", bg="#0d1626", fg=MUTED, font=kfont(12, True), cursor="hand2", padx=4)
        close_btn.pack(side="right")
        close_btn.bind("<Button-1>", lambda e: self.quit())
        min_btn = tk.Label(brand, text="—", bg="#0d1626", fg=MUTED, font=kfont(12, True), cursor="hand2", padx=4)
        min_btn.pack(side="right", padx=(0, 6))
        min_btn.bind("<Button-1>", lambda e: self._minimize_to_mini())

        self.mode_badge = tk.Label(self.sidebar, text="무료 AI 조종사", bg=PANEL2, fg=GREEN, font=kfont(9, True), padx=8, pady=2)
        self.mode_badge.pack(anchor="w", padx=14, pady=(0, 10))

        # 메뉴 탭: 💬 채팅 & 조종 / 📜 기억 & 기록 / ⚙️ 설정
        for key, label in (("chat", "💬 채팅 & 조종"), ("memory", "📜 기억 & 기록"), ("settings", "⚙️ 설정")):
            b = tk.Button(
                self.sidebar, text=label, anchor="w", command=lambda k=key: self.show_page(k),
                bg="#0d1626", fg=FG, activebackground=PANEL2, activeforeground=SKY, relief="flat",
                font=kfont(11, True), padx=14, pady=9, cursor="hand2", bd=0,
            )
            b.pack(fill="x", padx=8, pady=2)
            self.tab_btns[key] = b

        tk.Label(self.sidebar, text="최근 실행", bg="#0d1626", fg=MUTED, font=kfont(9, True), anchor="w").pack(
            fill="x", padx=16, pady=(14, 2)
        )
        self.hist_list = tk.Listbox(
            self.sidebar, bg="#0a1426", fg=FG, selectbackground=PANEL2, selectforeground=SKY,
            highlightthickness=0, bd=0, font=kfont(9, False), activestyle="none", height=8,
        )
        self.hist_list.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        self.hist_list.bind("<Double-Button-1>", self._on_history_pick)

        self.btn_mini_toggle = tk.Button(
            self.sidebar, text="🗂 미니바 보이기", command=self.toggle_mini, bg=PANEL2, fg=SKY,
            activebackground="#26385a", activeforeground=SKY, relief="flat", font=kfont(9, True),
            padx=8, pady=6, cursor="hand2", bd=0,
        )
        self.btn_mini_toggle.pack(fill="x", padx=10, pady=(2, 4))

        self.btn_stop_side = tk.Button(
            self.sidebar, text="■ 비상 정지 (Esc×3)", command=self.request_stop, bg=DANGER, fg="#ffffff",
            activebackground="#b91c1c", activeforeground="#ffffff", relief="flat", font=kfont(9, True),
            padx=8, pady=6, cursor="hand2", bd=0,
        )
        self.btn_stop_side.pack(fill="x", padx=10, pady=(0, 6))

        self.status_var = tk.StringVar(value="")
        self.status_lbl = tk.Label(
            self.sidebar, textvariable=self.status_var, bg="#0d1626", fg=MUTED, font=kfont(8, False),
            anchor="w", justify="left", wraplength=212,
        )
        self.status_lbl.pack(fill="x", padx=12, pady=(0, 10))

        # 사이드바를 잡고 창 이동
        for w in (self.sidebar, brand, self.logo, self.mode_badge):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

        # ---------------- 오른쪽 메인 영역 ----------------
        self.main_frame = tk.Frame(body, bg=PANEL)
        self.main_frame.pack(side="left", fill="both", expand=True)

        self.pages = {
            "chat": self._build_chat_page(self.main_frame),
            "memory": self._build_memory_page(self.main_frame),
            "settings": self._build_settings_page(self.main_frame),
        }
        self.show_page("chat")

    def _build_chat_page(self, parent):
        page = tk.Frame(parent, bg=PANEL)
        head = tk.Frame(page, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(14, 4))
        tk.Label(head, text="💬 채팅 & 조종", bg=PANEL, fg=FG, font=kfont(15, True)).pack(side="left")
        tk.Label(head, text="말하거나 적으면 AI가 화면을 보고 대신 해요", bg=PANEL, fg=MUTED, font=kfont(9, False)).pack(side="left", padx=(10, 0))

        self.chat_box = tk.Frame(page, bg="#0a1426", highlightthickness=1, highlightbackground="#24365a")
        self.chat_box.pack(fill="both", expand=True, padx=18, pady=(8, 8))
        self.chat_text = tk.Text(
            self.chat_box, bg="#0a1426", fg=FG, insertbackground=SKY, relief="flat", bd=0, wrap="word",
            font=kfont(10, False), padx=12, pady=10, state="disabled", cursor="arrow",
        )
        self.chat_text.pack(side="left", fill="both", expand=True)
        chat_scroll = tk.Scrollbar(self.chat_box, command=self.chat_text.yview, bg=PANEL2, troughcolor="#0a1426", bd=0, highlightthickness=0)
        chat_scroll.pack(side="right", fill="y")
        self.chat_text.configure(yscrollcommand=chat_scroll.set)
        self.chat_text.tag_configure("user", foreground=FG, font=kfont(10, True), spacing1=8, spacing3=2)
        self.chat_text.tag_configure("bot", foreground="#bae6fd", font=kfont(10, False), lmargin1=10, lmargin2=10, spacing3=4)
        self.chat_text.tag_configure("sys", foreground=MUTED, font=kfont(9, False), spacing3=4)
        self.chat_text.tag_configure("ok", foreground=GREEN, font=kfont(10, True), spacing3=4)
        self.chat_text.configure(state="normal")
        self.chat_text.insert(
            "end",
            "🪽 WingTap: 안녕! 나는 WingTap이야.\n"
            "\"유튜브 켜서 영상 틀어줘\", \"메모장에 숙제 적어줘\" 처럼 말해 봐!\n",
            "bot",
        )
        self.chat_text.configure(state="disabled")

        chips = tk.Frame(page, bg=PANEL)
        chips.pack(fill="x", padx=18, pady=(0, 6))
        for text in ("유튜브 켜서 영상 틀어줘", "메모장에 숙제 적어줘", "계산기 켜", "볼륨 올려", "스크린샷 찍어줘"):
            c = tk.Button(
                chips, text=text, command=lambda t=text: self.quick_chip(t), bg=PANEL2, fg=FG,
                activebackground="#26385a", activeforeground=SKY, relief="flat", font=kfont(9, False),
                padx=10, pady=4, cursor="hand2", bd=0,
            )
            c.pack(side="left", padx=(0, 6))

        bar = tk.Frame(page, bg=PANEL)
        bar.pack(fill="x", padx=18, pady=(0, 14))
        self.btn_mic = tk.Button(
            bar, text="🎤 마이크", command=self.on_mic, bg=PANEL2, fg=FG, activebackground="#26385a",
            activeforeground=FG, relief="flat", font=kfont(10, True), padx=10, pady=5, cursor="hand2", bd=0,
        )
        self.btn_mic.pack(side="left")

        self.entry_var = tk.StringVar()
        self.entry = tk.Entry(
            bar, textvariable=self.entry_var, bg="#0a1426", fg=FG, insertbackground=SKY,
            relief="flat", font=kfont(12, False), highlightthickness=1, highlightbackground="#24365a",
            highlightcolor=SKY,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=8, ipady=6)
        self.entry.bind("<Return>", lambda e: self.on_run())
        self._placeholder_on()

        self.btn_run = tk.Button(
            bar, text="▶ 실행", command=self.on_run, bg=GREEN, fg="#052e16", activebackground="#16a34a",
            activeforeground="#052e16", relief="flat", font=kfont(11, True), padx=14, pady=5, cursor="hand2", bd=0,
        )
        self.btn_run.pack(side="left")
        self.btn_stop = tk.Button(
            bar, text="■ 중지", command=self.request_stop, bg=DANGER, fg="#ffffff", activebackground="#b91c1c",
            activeforeground="#ffffff", relief="flat", font=kfont(11, True), padx=12, pady=5, cursor="hand2", bd=0,
        )
        self.btn_stop.pack(side="left", padx=(6, 0))
        return page

    def _build_memory_page(self, parent):
        page = tk.Frame(parent, bg=PANEL)
        head = tk.Frame(page, bg=PANEL)
        head.pack(fill="x", padx=18, pady=(14, 4))
        tk.Label(head, text="📜 기억 & 기록", bg=PANEL, fg=FG, font=kfont(15, True)).pack(side="left")
        tk.Label(head, text="성공한 명령과 별칭을 ~/.wingtap/memory.json 에 저장해 재활용해요", bg=PANEL, fg=MUTED, font=kfont(9, False)).pack(side="left", padx=(10, 0))

        box = tk.Frame(page, bg="#0a1426", highlightthickness=1, highlightbackground="#24365a")
        box.pack(fill="both", expand=True, padx=18, pady=(8, 8))
        self.memory_text = tk.Text(
            box, bg="#0a1426", fg=FG, relief="flat", bd=0, wrap="word", font=kfont(10, False),
            padx=12, pady=10, state="disabled", cursor="arrow",
        )
        self.memory_text.pack(side="left", fill="both", expand=True)
        ms = tk.Scrollbar(box, command=self.memory_text.yview, bg=PANEL2, troughcolor="#0a1426", bd=0, highlightthickness=0)
        ms.pack(side="right", fill="y")
        self.memory_text.configure(yscrollcommand=ms.set)

        alias_row = tk.Frame(page, bg=PANEL)
        alias_row.pack(fill="x", padx=18, pady=(0, 4))
        tk.Label(alias_row, text="별칭 추가", bg=PANEL, fg=MUTED, font=kfont(9, True)).pack(side="left")
        self.alias_name_var = tk.StringVar()
        self.alias_value_var = tk.StringVar()
        tk.Entry(alias_row, textvariable=self.alias_name_var, width=12, bg="#0a1426", fg=FG, insertbackground=SKY, relief="flat", font=kfont(9, False)).pack(side="left", padx=(6, 4), ipady=4)
        tk.Label(alias_row, text="→", bg=PANEL, fg=MUTED, font=kfont(9, True)).pack(side="left")
        tk.Entry(alias_row, textvariable=self.alias_value_var, width=40, bg="#0a1426", fg=FG, insertbackground=SKY, relief="flat", font=kfont(9, False)).pack(side="left", padx=(4, 6), ipady=4, fill="x", expand=True)
        tk.Button(alias_row, text="＋ 저장", command=self.add_alias_from_ui, bg=PANEL2, fg=SKY, relief="flat", font=kfont(9, True), padx=10, pady=3, cursor="hand2", bd=0).pack(side="left")

        btns = tk.Frame(page, bg=PANEL)
        btns.pack(fill="x", padx=18, pady=(4, 14))
        tk.Button(btns, text="🔄 새로고침", command=self.refresh_memory_view, bg=PANEL2, fg=FG, relief="flat", font=kfont(9, True), padx=12, pady=5, cursor="hand2", bd=0).pack(side="left")
        tk.Button(btns, text="🗑 기억 모두 지우기", command=self.clear_memory, bg=PANEL2, fg=MUTED, relief="flat", font=kfont(9, True), padx=12, pady=5, cursor="hand2", bd=0).pack(side="left", padx=(6, 0))
        tk.Label(btns, text="예) 유튜브 → https://www.youtube.com", bg=PANEL, fg=MUTED, font=kfont(8, False)).pack(side="left", padx=(10, 0))
        return page

    def _build_settings_page(self, parent):
        page = tk.Frame(parent, bg=PANEL)
        canvas = tk.Canvas(page, bg=PANEL, highlightthickness=0, bd=0)
        canvas.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(page, command=canvas.yview, bg=PANEL2, troughcolor=PANEL, bd=0, highlightthickness=0)
        sb.pack(side="right", fill="y")
        canvas.configure(yscrollcommand=sb.set)
        inner = tk.Frame(canvas, bg=PANEL)
        win_id = canvas.create_window((0, 0), window=inner, anchor="nw")
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win_id, width=e.width))

        tk.Label(inner, text="⚙️ 설정", bg=PANEL, fg=FG, font=kfont(15, True)).pack(anchor="w", padx=18, pady=(14, 8))

        def card(title, sub=""):
            f = tk.Frame(inner, bg="#0d1626", highlightthickness=1, highlightbackground="#24365a", padx=14, pady=10)
            f.pack(fill="x", padx=18, pady=(0, 10))
            if title:
                tk.Label(f, text=title, bg="#0d1626", fg=SKY, font=kfont(11, True)).pack(anchor="w")
            if sub:
                tk.Label(f, text=sub, bg="#0d1626", fg=MUTED, font=kfont(8, False), justify="left", wraplength=660).pack(anchor="w", pady=(2, 4))
            return f

        # 1) AI API 키 (Gemini · Groq · OpenRouter · OpenAI)
        c1 = card(
            "🔑 무료 AI API 키 (Gemini · Groq · OpenRouter · OpenAI)",
            "Gemini: aistudio.google.com/apikey 에서 무료 발급 (AIza… / AQ.…)\n"
            "Groq: console.groq.com 에서 무료 발급 (gsk_…, 신용카드 X)\n"
            "OpenRouter: openrouter.ai/keys (sk-or-…) · OpenAI: platform.openai.com/api-keys (sk-…)\n"
            "gsk_ → Groq, sk-or- → OpenRouter, sk- → OpenAI, 그 외(AIza…/AQ.…) → Gemini로 자동 연결돼요. 키는 ~/.wingtap/config.json 에만 저장됩니다.",
        )
        r1 = tk.Frame(c1, bg="#0d1626")
        r1.pack(fill="x", pady=(4, 2))
        self.key_var = tk.StringVar(value=self.cfg.get("gemini_api_key", ""))
        self.key_entry = tk.Entry(
            r1, textvariable=self.key_var, show="•", bg="#0a1426", fg=FG, insertbackground=SKY, relief="flat",
            font=kfont(10, False), highlightthickness=1, highlightbackground="#24365a", highlightcolor=SKY,
        )
        self.key_entry.pack(side="left", fill="x", expand=True, ipady=5)
        tk.Button(r1, text="보기", command=self._toggle_key_visible, bg=PANEL2, fg=FG, relief="flat", font=kfont(9, True), padx=8, pady=3, cursor="hand2", bd=0).pack(side="left", padx=(6, 0))
        r2 = tk.Frame(c1, bg="#0d1626")
        r2.pack(fill="x", pady=(6, 0))
        tk.Label(r2, text="Gemini 모델", bg="#0d1626", fg=MUTED, font=kfont(9, False)).pack(side="left")
        self.model_var = tk.StringVar(value=self.cfg.get("model", DEFAULT_MODEL))
        combo = ttk.Combobox(r2, textvariable=self.model_var, values=MODEL_CHOICES, state="normal", font=kfont(9, False), width=22)
        combo.pack(side="left", padx=(6, 10))
        tk.Button(r2, text="💾 키·모델 저장", command=self.save_key_from_settings, bg=GREEN, fg="#052e16", relief="flat", font=kfont(9, True), padx=12, pady=4, cursor="hand2", bd=0).pack(side="left")
        self.key_status_lbl = tk.Label(c1, text="", bg="#0d1626", fg=MUTED, font=kfont(8, False))
        self.key_status_lbl.pack(anchor="w", pady=(6, 0))
        self._refresh_key_status()

        # 2) 모드
        c2 = card("🧭 모드 선택")
        self.mode_var = tk.StringVar(value=self.cfg.get("mode", "auto"))
        for val, label in (
            ("auto", "🤖 자동 (키가 있으면 AI, 없으면 기본)"),
            ("ai", "✨ AI 모드 (Gemini · Groq · OpenRouter · OpenAI — 화면을 보고 최대 8단계)"),
            ("macro", "⚡ 기본(오프라인) 모드 (키 없이 0원)"),
        ):
            tk.Radiobutton(
                c2, text=label, value=val, variable=self.mode_var, command=self._on_mode_change, bg="#0d1626", fg=FG,
                selectcolor=PANEL2, activebackground="#0d1626", activeforeground=SKY, font=kfont(9, False),
                highlightthickness=0, bd=0, cursor="hand2", anchor="w",
            ).pack(fill="x", anchor="w")
        self.mode_var.trace_add("write", lambda *a: self._update_badge())
        self._update_badge()

        # 3) AI 커서 오버레이
        c3 = card("🎯 AI 커서 오버레이", "AI가 클릭·드래그·이동할 때 화면 위로 빛나는 화살표 커서가 날아가고 클릭 리플이 퍼져요.")
        r3 = tk.Frame(c3, bg="#0d1626")
        r3.pack(fill="x", pady=(4, 2))
        tk.Label(r3, text="색상", bg="#0d1626", fg=MUTED, font=kfont(9, False)).pack(side="left")
        cur_color = self.cfg.get("cursor_color", CURSOR_GLOW)
        labels = [f"{n} ({h})" for n, h in self.COLORS]
        cur_color_label = next((lab for lab in labels if cur_color in lab), labels[0])
        self.cursor_color_var = tk.StringVar(value=cur_color_label)
        om1 = tk.OptionMenu(r3, self.cursor_color_var, *labels, command=lambda *_: self._on_cursor_setting())
        om1.configure(bg=PANEL2, fg=FG, activebackground="#26385a", activeforeground=SKY, relief="flat", highlightthickness=0, bd=0, font=kfont(9, False))
        om1.pack(side="left", padx=(6, 14))
        tk.Label(r3, text="속도", bg="#0d1626", fg=MUTED, font=kfont(9, False)).pack(side="left")
        cur_speed = float(self.cfg.get("cursor_speed", 1.0) or 1.0)
        slabel_list = [f"{n} ({v}x)" for n, v in self.SPEEDS]
        cur_speed_label = next((lab for lab in slabel_list if f"({cur_speed}x)" in lab), slabel_list[1])
        self.cursor_speed_var = tk.StringVar(value=cur_speed_label)
        om2 = tk.OptionMenu(r3, self.cursor_speed_var, *slabel_list, command=lambda *_: self._on_cursor_setting())
        om2.configure(bg=PANEL2, fg=FG, activebackground="#26385a", activeforeground=SKY, relief="flat", highlightthickness=0, bd=0, font=kfont(9, False))
        om2.pack(side="left", padx=(6, 0))

        # 4) 안전 · 동작
        c4 = card("🛡 안전 · 동작")
        self.confirm_var = tk.BooleanVar(value=bool(self.cfg.get("confirm_mode", False)))
        tk.Checkbutton(
            c4, text="확인 모드 — 모든 동작 전 3초 카운트다운", variable=self.confirm_var, command=self._on_confirm_toggle,
            bg="#0d1626", fg=FG, selectcolor=PANEL2, activebackground="#0d1626", activeforeground=FG,
            font=kfont(9, False), highlightthickness=0, bd=0, cursor="hand2", anchor="w",
        ).pack(fill="x", anchor="w")
        self.auto_min_var = tk.BooleanVar(value=bool(self.cfg.get("auto_minimize", False)))
        tk.Checkbutton(
            c4, text="실행 중 창 자동 최소화 (미니바로 조종)", variable=self.auto_min_var, command=self._on_confirm_toggle,
            bg="#0d1626", fg=FG, selectcolor=PANEL2, activebackground="#0d1626", activeforeground=FG,
            font=kfont(9, False), highlightthickness=0, bd=0, cursor="hand2", anchor="w",
        ).pack(fill="x", anchor="w")
        r4 = tk.Frame(c4, bg="#0d1626")
        r4.pack(fill="x", pady=(4, 0))
        tk.Label(r4, text="플로팅 미니바 위치", bg="#0d1626", fg=MUTED, font=kfont(9, False)).pack(side="left")
        self.mini_pos_var = tk.StringVar(value="상단" if self.cfg.get("mini_pos") == "top" else "하단")
        om3 = tk.OptionMenu(r4, self.mini_pos_var, "하단", "상단", command=lambda *_: self._on_confirm_toggle())
        om3.configure(bg=PANEL2, fg=FG, activebackground="#26385a", activeforeground=SKY, relief="flat", highlightthickness=0, bd=0, font=kfont(9, False))
        om3.pack(side="left", padx=(6, 12))
        tk.Button(r4, text="🗂 미니바 보이기/숨기기", command=self.toggle_mini, bg=PANEL2, fg=SKY, relief="flat", font=kfont(9, True), padx=10, pady=3, cursor="hand2", bd=0).pack(side="left")

        # 5) 사용법
        card(
            "📖 사용법",
            "① '💬 채팅 & 조종'에서 말하거나 입력 → ▶ 실행 (또는 Enter)\n"
            "② 복합 명령 예) \"유튜브 켜서 영상 틀어줘\", \"볼륨 올려, 스크린샷 찍어줘\" — 순서대로 이어서 실행\n"
            "③ AI 모드: 1단계 실행 → 새 화면 캡처 → 다음 단계 판단 → done일 때까지 최대 8단계\n"
            "④ 성공한 명령은 '📜 기억 & 기록'에 저장되고 별칭·AI 힌트로 재활용\n"
            "⑤ Esc 3번 연타 · 모서리로 마우스 · ■ 중지 = 어디서든 즉시 정지",
        )
        return page

    # -- 플로팅 미니바 (상단/하단 전환) ---------------------------------------
    def _build_mini_bar(self):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.configure(bg=SKY)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        wrap = tk.Frame(win, bg=PANEL, padx=8, pady=6)
        wrap.pack(fill="both", expand=True, padx=2, pady=2)
        self.mini_win = win
        self.mini_frame = wrap

        drag = tk.Label(wrap, text="🪽", bg=PANEL, fg=SKY, font=kfont(11, True), cursor="fleur", padx=4)
        drag.pack(side="left")
        drag.bind("<Button-1>", self._mini_drag_start)
        drag.bind("<B1-Motion>", self._mini_drag_move)

        self.mini_status_var = tk.StringVar(value="준비 완료")
        tk.Label(wrap, textvariable=self.mini_status_var, bg=PANEL, fg=MUTED, font=kfont(9, False), width=24, anchor="w").pack(side="left", padx=(4, 6))

        self.mini_btn_mic = tk.Button(wrap, text="🎤", command=self.on_mic, bg=PANEL2, fg=FG, relief="flat", font=kfont(10, True), padx=8, pady=3, cursor="hand2", bd=0)
        self.mini_btn_mic.pack(side="left")

        self.mini_entry_var = tk.StringVar()
        self.mini_entry = tk.Entry(
            wrap, textvariable=self.mini_entry_var, bg="#0a1426", fg=FG, insertbackground=SKY, relief="flat",
            font=kfont(11, False), highlightthickness=1, highlightbackground="#24365a", highlightcolor=SKY, width=32,
        )
        self.mini_entry.pack(side="left", fill="x", expand=True, padx=6, ipady=4)
        self.mini_entry.bind("<Return>", lambda e: self.on_run(self.mini_entry_var.get()))

        tk.Button(wrap, text="▶", command=lambda: self.on_run(self.mini_entry_var.get()), bg=GREEN, fg="#052e16", relief="flat", font=kfont(11, True), padx=10, pady=3, cursor="hand2", bd=0).pack(side="left")
        tk.Button(wrap, text="■", command=self.request_stop, bg=DANGER, fg="#ffffff", relief="flat", font=kfont(11, True), padx=10, pady=3, cursor="hand2", bd=0).pack(side="left", padx=(4, 0))
        tk.Button(wrap, text="⤢", command=self._expand_from_mini, bg=PANEL2, fg=SKY, relief="flat", font=kfont(11, True), padx=8, pady=3, cursor="hand2", bd=0).pack(side="left", padx=(4, 0))

        win.withdraw()
        self._mini_visible = False

    def _position_mini(self):
        try:
            self.mini_win.update_idletasks()
            mw = max(640, self.mini_win.winfo_reqwidth())
            mh = max(44, self.mini_win.winfo_reqheight())
            sw = self.mini_win.winfo_screenwidth()
            sh = self.mini_win.winfo_screenheight()
            x = max(0, (sw - mw) // 2)
            y = 14 if str(self.cfg.get("mini_pos", "bottom")) == "top" else max(0, sh - mh - 70)
            self.mini_win.geometry(f"{mw}x{mh}+{x}+{y}")
        except Exception:
            pass

    def toggle_mini(self):
        try:
            if self._mini_visible:
                self.mini_win.withdraw()
                self._mini_visible = False
                self.btn_mini_toggle.configure(text="🗂 미니바 보이기")
            else:
                self._position_mini()
                self.mini_win.deiconify()
                self.mini_win.lift()
                try:
                    self.mini_win.attributes("-topmost", True)
                except Exception:
                    pass
                self._mini_visible = True
                self.btn_mini_toggle.configure(text="🗂 미니바 숨기기")
        except Exception:
            pass

    def _minimize_to_mini(self):
        if not self._mini_visible:
            self.toggle_mini()
        try:
            self.root.iconify()
        except Exception:
            pass

    def _expand_from_mini(self):
        try:
            if self._mini_visible:
                self.mini_win.withdraw()
                self._mini_visible = False
                self.btn_mini_toggle.configure(text="🗂 미니바 보이기")
            self.root.deiconify()
            self.root.lift()
            self.root.focus_force()
        except Exception:
            pass

    def _mini_drag_start(self, e):
        self._mini_drag["x"] = e.x_root - self.mini_win.winfo_x()
        self._mini_drag["y"] = e.y_root - self.mini_win.winfo_y()

    def _mini_drag_move(self, e):
        try:
            self.mini_win.geometry(f"+{e.x_root - self._mini_drag['x']}+{e.y_root - self._mini_drag['y']}")
        except Exception:
            pass

    # -- 페이지 전환 / 채팅 로그 / 기록 --------------------------------------
    def show_page(self, key: str):
        if key not in self.pages:
            return
        self.current_page = key
        for k, frame in self.pages.items():
            try:
                frame.pack_forget()
            except Exception:
                pass
        self.pages[key].pack(fill="both", expand=True)
        for k, b in self.tab_btns.items():
            try:
                b.configure(bg=PANEL2 if k == key else "#0d1626", fg=SKY if k == key else FG)
            except Exception:
                pass
        if key == "memory":
            self.refresh_memory_view()

    def chat_log(self, text: str, tag: str = "sys"):
        try:
            self.chat_text.configure(state="normal")
            self.chat_text.insert("end", str(text).rstrip() + "\n", tag)
            self.chat_text.see("end")
            self.chat_text.configure(state="disabled")
        except Exception:
            pass

    def quick_chip(self, text: str):
        if self.busy:
            self.set_status("아직 작업 중이에요! ■ 중지 후 다시 시도해 주세요.")
            return
        self._ph_active = False
        try:
            self.entry.configure(fg=FG)
        except Exception:
            pass
        self.entry_var.set(text)
        self.on_run(text)

    def _add_history(self, goal: str):
        goal = goal.strip()
        if not goal:
            return
        self.history = [goal] + [h for h in self.history if h != goal]
        self.history = self.history[:12]
        try:
            self.hist_list.delete(0, "end")
            for h in self.history:
                self.hist_list.insert("end", h)
        except Exception:
            pass

    def _on_history_pick(self, _e=None):
        try:
            sel = self.hist_list.curselection()
            if not sel:
                return
            goal = self.hist_list.get(sel[0])
            self._ph_active = False
            self.entry.configure(fg=FG)
            self.entry_var.set(goal)
        except Exception:
            pass

    # -- 기억 화면 ----------------------------------------------------------
    def _render_memory(self) -> str:
        mem = self.mem
        rows = [r for r in (mem.get("successes", []) or []) if isinstance(r, dict)]
        rows.sort(key=lambda r: str(r.get("last", "")), reverse=True)
        lines = ["📜 성공해서 기억한 명령", ""]
        if not rows:
            lines.append("  아직 없어요. 명령이 성공하면 여기에 차곡차곡 쌓여요.")
        for r in rows[:30]:
            last = str(r.get("last", "")).replace("T", " ")[:16]
            lines.append(f"  · {r.get('command', '')}   ({r.get('count', 1)}번 · {r.get('mode', 'macro')} · {last})")
        lines += ["", "🏷 사용자 별칭"]
        aliases = mem.get("aliases", {}) or {}
        if not aliases:
            lines.append("  아직 없어요. 아래에서 '유튜브 → https://www.youtube.com' 처럼 추가해 보세요.")
        for k, v in aliases.items():
            lines.append(f"  · {k} → {v}")
        lines += ["", "💡 별칭은 오프라인·AI 모드 모두에서 인식되고, 최근 성공 명령은 AI 프롬프트 힌트로 쓰여요."]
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
        self.set_status(f"🏷 별칭 저장: {name} → {value}")

    def clear_memory(self):
        self.mem = load_memory()
        self.mem["successes"] = []
        save_memory(self.mem)
        self.refresh_memory_view()
        self.set_status("🧹 기억한 명령을 비웠어요 (별칭은 유지)")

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
            if key:
                engine = api_engine(key)
                extra = {
                    "Groq": " · 비전 qwen/qwen3.8-27b · 텍스트 gpt-oss-120b",
                    "OpenRouter": " · 비전/텍스트 google/gemini-2.5-flash → 무료 qwen3-vl-8b:free 폴백",
                    "OpenAI": f" · {OPENAI_TEXT_MODEL}",
                    "Gemini": f" · {self.cfg.get('model', DEFAULT_MODEL)}",
                }.get(engine, "")
                self.key_status_lbl.configure(text=f"✅ 키 저장됨 ({key[:6]}…{key[-4:]}) · 엔진: {engine}{extra} · AI 모드 사용 가능", fg=GREEN)
            else:
                self.key_status_lbl.configure(text="저장된 키 없음 · 지금은 0원 기본(오프라인) 모드로 동작해요", fg=AMBER)
        except Exception:
            pass

    def save_key_from_settings(self):
        try:
            key = self.key_var.get().strip()
            self.cfg["gemini_api_key"] = key
            self.cfg["model"] = self.model_var.get().strip() or DEFAULT_MODEL
            save_config(self.cfg)
            self._update_badge()
            self._refresh_key_status()
            if not key:
                self.set_status("키를 지웠어요. 0원 기본 모드로 동작해요.")
            elif is_groq_key(key):
                self.set_status("🔑 Groq API 키를 저장했어요! 이제 Groq AI 모드로 쓸 수 있어요.")
            elif is_openrouter_key(key):
                self.set_status("🔑 OpenRouter API 키를 저장했어요! 이제 OpenRouter AI 모드로 쓸 수 있어요.")
            elif is_openai_key(key):
                self.set_status("🔑 OpenAI API 키를 저장했어요! 이제 OpenAI AI 모드로 쓸 수 있어요.")
            elif key.startswith("AIza") or key.startswith("AQ."):
                self.set_status("🔑 Gemini API 키를 저장했어요! 이제 Gemini AI 모드로 쓸 수 있어요.")
            else:
                self.set_status("저장했어요. 다만 키는 Gemini(AIza…/AQ.…), Groq(gsk_…), OpenRouter(sk-or-…), OpenAI(sk-…) 로 시작해요 — 확인해 보세요.")
        except Exception:
            pass

    def _on_cursor_setting(self):
        try:
            col = CURSOR_GLOW
            for n, hx in self.COLORS:
                if hx in self.cursor_color_var.get() or self.cursor_color_var.get().startswith(n):
                    col = hx
                    break
            spd = 1.0
            for n, v in self.SPEEDS:
                if self.cursor_speed_var.get().startswith(n):
                    spd = v
                    break
            self.cfg["cursor_color"] = col
            self.cfg["cursor_speed"] = spd
            save_config(self.cfg)
            self.overlay.set_cursor_style(col, spd)
            self.set_status(f"🎯 AI 커서 설정: {col} · {spd}x")
        except Exception:
            pass

    def _on_confirm_toggle(self):
        try:
            self.cfg["confirm_mode"] = bool(self.confirm_var.get())
            self.cfg["auto_minimize"] = bool(self.auto_min_var.get())
            self.cfg["mini_pos"] = "top" if self.mini_pos_var.get() == "상단" else "bottom"
            save_config(self.cfg)
            if getattr(self, "_mini_visible", False):
                self._position_mini()
        except Exception:
            pass

    def _placeholder_on(self):
        if not self.entry_var.get():
            self.entry.configure(fg=MUTED)
            if not getattr(self, "_ph_active", False):
                self._ph_active = True
                self.entry_var.set("무엇을 해 줄까요? 예) 유튜브 켜서 영상 틀어줘")
        self.entry.bind("<FocusIn>", self._ph_clear)
        self.entry.bind("<FocusOut>", lambda e: self._placeholder_on())

    def _ph_clear(self, _e=None):
        if getattr(self, "_ph_active", False):
            self._ph_active = False
            self.entry.delete(0, "end")
            self.entry.configure(fg=FG)

    def _get_goal(self) -> str:
        if getattr(self, "_ph_active", False):
            return ""
        return self.entry_var.get().strip()

    def _drag_start(self, e):
        self._drag["x"] = e.x_root - self.root.winfo_x()
        self._drag["y"] = e.y_root - self.root.winfo_y()

    def _drag_move(self, e):
        try:
            self.root.geometry(f"+{e.x_root - self._drag['x']}+{e.y_root - self._drag['y']}")
        except Exception:
            pass

    def _on_mode_change(self):
        self.cfg["mode"] = self.mode_var.get()
        save_config(self.cfg)

    def _update_badge(self):
        raw_key = self.cfg.get("gemini_api_key", "").strip()
        key = bool(raw_key)
        engine = api_engine(raw_key) if key else ""
        m = self.mode_var.get()
        if m == "macro":
            text, color = "⚡ 오프라인 매크로 모드", AMBER
        elif m == "ai":
            text, color = (f"✨ {engine} AI 모드", GREEN) if key else ("✨ AI 모드 · 키 필요", DANGER)
        else:
            text, color = (f"🤖 자동 · {engine} AI", GREEN) if key else ("🤖 자동 · 매크로 모드", SKY)
        try:
            self.mode_badge.configure(text=text, fg=color)
        except Exception:
            pass

    # -- 상태 표시 / 스레드 헬퍼 -------------------------------------------
    def set_status(self, msg: str):
        try:
            self.status_var.set(str(msg)[:120])
        except Exception:
            pass
        try:
            self.mini_status_var.set(str(msg)[:40])
        except Exception:
            pass

    def ui(self, fn, *args, **kw):
        def _call():
            try:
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
        self.stop_event.set()
        self.esc_guard.stop()
        try:
            self.overlay.hide()
        except Exception:
            pass
        try:
            if getattr(self, "_mini_visible", False):
                self.mini_win.withdraw()
        except Exception:
            pass
        try:
            self.root.destroy()
        except Exception:
            pass

    def _on_esc_triple(self):
        if self.busy:
            self.ui(self.request_stop, "🛑 Esc 3번 연타! 바로 멈췄어요.")

    def request_stop(self, msg="🛑 정지! 멈췄어요."):
        self.stop_event.set()
        self.set_status(msg)

    # -- API 키 다이얼로그 --------------------------------------------------
    def open_key_dialog(self):
        dlg = tk.Toplevel(self.root)
        dlg.title("AI API 키 (Gemini · Groq · OpenRouter · OpenAI)")
        dlg.configure(bg=PANEL)
        dlg.geometry("560x430")
        dlg.attributes("-topmost", True)
        dlg.transient(self.root)
        dlg.grab_set()

        tk.Label(dlg, text="🔑 AI API 키 (Gemini · Groq · OpenRouter · OpenAI)", bg=PANEL, fg=SKY, font=kfont(14, True)).pack(anchor="w", padx=18, pady=(16, 4))
        guide = (
            "Gemini:     1) aistudio.google.com/apikey → Create API key (AIza… / AQ.…)\n"
            "Groq:       1) console.groq.com → API Keys → Create API Key (gsk_…)\n"
            "OpenRouter: openrouter.ai/keys → Create Key (sk-or-…)\n"
            "OpenAI:     platform.openai.com/api-keys → Create new secret key (sk-…)\n"
            "3) 만든 키를 아래에 붙여넣고 [저장] — gsk_→Groq, sk-or-→OpenRouter, sk-→OpenAI, 그 외→Gemini 자동 연결"
        )
        tk.Label(dlg, text=guide, bg=PANEL, fg=FG, font=kfont(10, False), justify="left").pack(anchor="w", padx=18)

        tk.Label(dlg, text="API 키", bg=PANEL, fg=MUTED, font=kfont(9, False)).pack(anchor="w", padx=18, pady=(12, 2))
        key_var = tk.StringVar(value=self.cfg.get("gemini_api_key", ""))
        key_entry = tk.Entry(dlg, textvariable=key_var, show="•", bg="#0a1426", fg=FG, insertbackground=SKY,
                             relief="flat", font=kfont(10, False), highlightthickness=1,
                             highlightbackground="#24365a", highlightcolor=SKY)
        key_entry.pack(fill="x", padx=18, ipady=5)

        tk.Label(dlg, text="모델", bg=PANEL, fg=MUTED, font=kfont(9, False)).pack(anchor="w", padx=18, pady=(10, 2))
        model_var = tk.StringVar(value=self.cfg.get("model", DEFAULT_MODEL))
        combo = ttk.Combobox(dlg, textvariable=model_var, values=MODEL_CHOICES, state="normal", font=kfont(10, False))
        combo.pack(fill="x", padx=18)

        note_var = tk.StringVar(value="※ 키는 이 컴퓨터의 ~/.wingtap/config.json 에만 저장돼요. 외부로 보내지 않아요.")
        tk.Label(dlg, textvariable=note_var, bg=PANEL, fg=MUTED, font=kfont(8, False), wraplength=480, justify="left").pack(anchor="w", padx=18, pady=(8, 4))

        def do_save():
            key = key_var.get().strip()
            self.cfg["gemini_api_key"] = key
            self.cfg["model"] = model_var.get().strip() or DEFAULT_MODEL
            save_config(self.cfg)
            self._update_badge()
            if key:
                self.set_status(f"🔑 {api_engine(key)} API 키를 저장했어요! 이제 {api_engine(key)} AI 모드로 쓸 수 있어요.")
            else:
                self.set_status("API 키를 지웠어요.")
            dlg.destroy()

        def do_clear():
            key_var.set("")
            note_var.set("키를 지우고 [저장]을 누르면 삭제돼요.")

        btns = tk.Frame(dlg, bg=PANEL)
        btns.pack(fill="x", padx=18, pady=14)
        tk.Button(btns, text="저장", command=do_save, bg=GREEN, fg="#052e16", relief="flat",
                  font=kfont(10, True), padx=16, pady=5, cursor="hand2", bd=0).pack(side="right")
        tk.Button(btns, text="취소", command=dlg.destroy, bg=PANEL2, fg=FG, relief="flat",
                  font=kfont(10, True), padx=14, pady=5, cursor="hand2", bd=0).pack(side="right", padx=(0, 8))
        tk.Button(btns, text="키 지우기", command=do_clear, bg=PANEL2, fg=MUTED, relief="flat",
                  font=kfont(9, False), padx=10, pady=5, cursor="hand2", bd=0).pack(side="left")

    # -- 음성 입력 ----------------------------------------------------------
    def on_mic(self):
        if self.busy:
            self.set_status("아직 작업 중이에요! ■ 중지 후 다시 말해 주세요.")
            return
        if sr is None:
            messagebox.showinfo(
                "마이크 사용 불가",
                "음성 입력에 필요한 SpeechRecognition 이 설치되어 있지 않아요.\n"
                "run_windows.bat 으로 실행하거나 pip install -r requirements.txt 를 해 주세요.\n"
                "텍스트로 입력해도 똑같이 동작해요!",
            )
            return
        self.set_status("🎤 듣고 있어요... 말해 주세요!")
        self.btn_mic.configure(state="disabled")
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
            self.ui(self._after_listen, None, str(e))

    def _after_listen(self, text, err=None):
        try:
            self.btn_mic.configure(state="normal")
        except Exception:
            pass
        if text:
            if getattr(self, "_ph_active", False):
                self._ph_active = False
                self.entry.delete(0, "end")
                self.entry.configure(fg=FG)
            self.entry.delete(0, "end")
            self.entry.insert(0, text)
            self.set_status(f"🎤 들었어요: {text}")
            self.on_run(text)
        else:
            self.set_status(f"🎤 못 들었어요({err or '다시 시도'}) — 텍스트로 입력해 주세요.")

    # -- 실행 ---------------------------------------------------------------
    def on_run(self, text=None):
        goal = (text if isinstance(text, str) else self._get_goal()).strip()
        if not goal or (getattr(self, "_ph_active", False) and text is None):
            self.set_status("명령을 입력하거나 🎤 마이크를 눌러 주세요!")
            return
        if self.busy:
            self.set_status("아직 작업 중이에요! ■ 중지 후 다시 시도해 주세요.")
            return
        self.busy = True
        self.stop_event.clear()
        if getattr(self, "_ph_active", False):
            self._ph_active = False
        try:
            self.entry.delete(0, "end")
            self.entry.configure(fg=FG)
        except Exception:
            pass
        try:
            self.mini_entry_var.set("")
        except Exception:
            pass
        try:
            self.btn_run.configure(state="disabled")
        except Exception:
            pass
        self._add_history(goal)
        self.ui(self.chat_log, f"🧑 시온: {goal}", "user")
        self.set_status(f"🪽 '{goal}' 시작!")
        if self.cfg.get("auto_minimize") and not getattr(self, "_mini_visible", False):
            self.ui(self.toggle_mini)
        threading.Thread(target=self._worker, args=(goal,), daemon=True).start()

    def _worker(self, goal: str):
        try:
            mode = self.mode_var.get()
            key = self.cfg.get("gemini_api_key", "").strip()
            if mode == "macro" or (mode == "auto" and not key):
                self._run_macro(goal)
            else:
                if not key:
                    self.ui(self.set_status, "🔑 AI API 키가 없어요 → ⚙️ 설정 탭에서 Gemini / Groq / OpenRouter / OpenAI 키를 넣어 주세요.")
                    self.ui(self.overlay.show_card, "AI API 키가 필요해요!\n⚙️ 설정 탭에서 Gemini(AIza…/AQ.…), Groq(gsk_…), OpenRouter(sk-or-…), OpenAI(sk-…) 키를 넣어 주세요.\n(또는 ⚡ 오프라인 매크로 모드로 바꿔 보세요)", AMBER)
                    self.stop_event.wait(2.6)
                else:
                    self._run_ai(goal, key)
        except pyautogui.FailSafeException:  # type: ignore[union-attr]
            self.ui(self.set_status, "🛑 마우스가 화면 모서리로 가서 비상정지했어요!")
            self.ui(self.overlay.show_card, "🛑 비상정지! 마우스를 화면 모서리로 옮겨서 멈췄어요.", AMBER)
            self.ui(self.chat_log, "🛑 마우스가 화면 모서리로 가서 비상정지했어요!", "sys")
            time.sleep(1.6)
        except Exception as e:  # noqa
            traceback.print_exc()
            msg = f"앗, 문제가 생겼어요: {e}"
            self.ui(self.set_status, msg)
            self.ui(self.overlay.show_card, msg, DANGER)
            self.ui(self.chat_log, msg, "sys")
            time.sleep(2.2)
        finally:
            self.ui(self._finish)

    def _finish(self):
        self.busy = False
        self.stop_event.clear()
        try:
            self.overlay.hide()
            self.btn_run.configure(state="normal")
        except Exception:
            pass
        self.set_status("준비 완료! 무엇을 해 줄까요? · Esc 3번 연타 = 비상정지")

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

    # -- (1) AI 모드 (Gemini · Groq · OpenRouter · OpenAI 자동 선택) ------------------
    def _run_ai(self, goal: str, api_key: str):
        model = (self.cfg.get("model") or DEFAULT_MODEL).strip()
        engine = api_engine(api_key)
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
                return
            self.ui(self.set_status, f"👀 화면을 보는 중... ({step}/{max_steps})")
            png, sw, sh = capture_screen(max_w=1280)

            self.ui(self.set_status, f"✨ {engine}가 생각 중... ({step}/{max_steps})")
            prompt = build_prompt(goal, history, step, max_steps, sw, sh, hint)
            raw = ask_ai(api_key, model, prompt, png)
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
                final_msg = message or "다 했어요!"
                completed = True
                self.ui(self.overlay.show_annotation, sw // 2, int(sh * 0.42), f"✅ {final_msg}", SKY)
                self.ui(self.set_status, f"✅ {final_msg}")
                self.ui(self.chat_log, f"✅ {final_msg}  ({len(history)}단계 실행)", "ok")
                self.stop_event.wait(2.0)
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
            bubble = message or default_msg
            color = AMBER if sensitive else GREEN

            self.ui(self.overlay.show_annotation, px, py, bubble, color, action, ex, ey)
            # 사용자가 AI 커서·동그라미·말풍선을 볼 시간 (Esc/중지로 언제든 취소 가능)
            if self.stop_event.wait(1.15):
                return

            if sensitive or self.confirm_var.get():
                tip = "민감한 동작이에요! 3초 뒤 실행할게요 (■ 중지로 취소)" if sensitive else "확인 모드: 3초 뒤 실행할게요"
                self.ui(self.set_status, f"⏳ {tip}")
                if not self._countdown(3, tip):
                    return

            self.ui(self.overlay.hide)
            self.stop_event.wait(0.08)

            desc = self.do_action(act, sw, sh)
            history.append(f"{step}. [{bubble}] → {desc}")
            self.ui(self.set_status, f"✦ {step}단계: {desc}")
            self.ui(self.chat_log, f"✦ {step}단계: {desc}", "sys")
            self.stop_event.wait(0.5)
        else:
            self.ui(self.overlay.show_card, f"⏱️ {max_steps}단계까지 했는데 아직 끝이 아니에요.\n더 구체적으로 다시 말해 주세요!", AMBER)
            self.ui(self.chat_log, f"⚠️ {max_steps}단계까지 했는데 아직 끝이 아니에요. 더 구체적으로 다시 말해 주세요!", "sys")
            self.stop_event.wait(2.0)

        if completed:
            self._record_success(goal, "ai")
            self.ui(self.chat_log, f"📜 '{goal}' 성공 기록을 기억해 뒀어요. (📜 기억 & 기록)", "sys")

    # -- (2) 오프라인 매크로 모드 -------------------------------------------
    def _run_macro(self, goal: str):
        parts = split_compound(goal)
        if not parts:
            return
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
                return
            if part.startswith("http"):
                url = part
                plan = {
                    "bubble": f"별칭으로 사이트를 열게요! 🌐",
                    "sensitive": False,
                    "done": "열었어요!",
                    "run": lambda u=url: (webbrowser.open(u), "별칭 사이트를 열었어요!")[1],
                }
            else:
                plan = self.macro_plan(part)
            if plan is None:
                all_ok = False
                self.ui(self.chat_log, f"❓ '{part}' — 아직 모르는 명령이에요. 예) 메모장 열어줘 · 계산기 열어줘 · 유튜브에서 로블록스 검색해줘 · 볼륨 올려 · 스크린샷 찍어줘", "sys")
                self.ui(self.overlay.show_card, "⚡ 매크로 모드에선 아직 모르는 명령이에요!\n예) 메모장 열어줘 · 계산기 열어줘 · 유튜브에서 로블록스 검색해줘\n볼륨 올려 · 스크린샷 찍어줘 · 창 전환 · 메모장에 숙제 적어줘\n✨ Gemini · Groq · OpenRouter · OpenAI API 키를 넣으면 AI가 뭐든 해요!", SKY)
                self.ui(self.set_status, f"⚡ '{part}' — 모르는 명령이에요")
                self.stop_event.wait(1.8)
                continue

            sensitive = bool(plan.get("sensitive"))
            color = AMBER if sensitive else GREEN
            bubble = plan.get("bubble", "실행할게요!")
            self.ui(self.chat_log, f"✦ ({idx + 1}/{len(parts)}) {bubble}", "sys")
            self.ui(self.overlay.show_annotation, px, py, bubble, color)
            if self.stop_event.wait(1.05):
                return
            if sensitive or self.confirm_var.get():
                tip = "민감한 동작이에요! 3초 뒤 실행할게요 (■ 중지로 취소)" if sensitive else "확인 모드: 3초 뒤 실행할게요"
                if not self._countdown(3, tip):
                    return
            self.ui(self.overlay.hide)
            self.stop_event.wait(0.08)

            result = plan["run"]()
            done_msg = result or plan.get("done", "완료!")
            self.ui(self.overlay.show_annotation, px, py, f"✅ {done_msg}", SKY)
            self.ui(self.set_status, f"✅ {done_msg}")
            self.ui(self.chat_log, f"✅ {done_msg}", "ok")
            self.stop_event.wait(1.4)

        if all_ok:
            self._record_success(goal, "macro")
            self.ui(self.chat_log, f"📜 '{goal}' 성공 기록을 기억해 뒀어요. (📜 기억 & 기록)", "sys")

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
