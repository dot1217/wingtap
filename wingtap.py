#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WingTap (윙탭) - 무료 AI 컴퓨터 조종사
=============================================================
화면을 보고, 동그라미·말풍선으로 어디를 누를지 알려 주고, 실제로 마우스·키보드를
움직여 주는 데스크톱 앱이에요. 비용은 0원!

두 가지 모드:
  (1) Gemini AI 모드  - 구글 계정으로 무료 발급(신용카드 X)하는 Gemini API 키만 있으면
                        화면을 캡처(mss) → Gemini Vision에 질문 → 0~1000 좌표/동작(JSON) 수신
                        → pyautogui로 실제 클릭·입력·단축키·스크롤 실행.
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
DEFAULT_MODEL = "gemini-2.5-flash"
MODEL_CHOICES = ["gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash"]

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
def load_config() -> dict:
    try:
        data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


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
def build_prompt(goal: str, history: list, step: int, max_steps: int, sw: int, sh: int) -> str:
    hist_lines = "\n".join(f"  - {h}" for h in history[-10:]) or "  (아직 없음)"
    os_name = "Windows" if IS_WIN else ("macOS" if IS_MAC else sys.platform)
    return f"""너는 지금 사용자의 컴퓨터 화면을 보고 마우스와 키보드를 직접 조작하는 AI 비서 '{APP_NAME}'다.
운영체제: {os_name}
화면 해상도: 가로 {sw}px, 세로 {sh}px
사용자의 목표: {goal}
현재 단계: {step} / {max_steps}
지금까지 한 동작:
{hist_lines}

규칙:
1. 첨부된 스크린샷은 방금 찍은 화면이다. 그 화면을 보고 '다음에 딱 한 동작'만 골라라. 좌표는 반드시 0~1000 정규화 좌표로 답하라. x=0은 화면 왼쪽 끝, x=1000은 오른쪽 끝, y=0은 맨 위, y=1000은 맨 아래다.
2. 클릭할 때는 대상(버튼·아이콘·글자)의 한가운데를 정확히 찍어라. 화면에 보이지 않는 것은 누르지 마라.
3. 글자를 입력하기 전에는 반드시 입력창을 먼저 클릭해야 한다. 클릭은 click, 다음 스텝에서 type을 따로 사용하라. 한 스텝에 한 동작만.
4. type은 지금 커서가 입력창 안에 있을 때만 사용하라. 한글도 그대로 text에 적으면 된다. 줄바꿈은 \\n.
5. 단축키는 hotkey로 keys 배열에 적는다. 예: 복사 ["ctrl","c"], 주소창 ["ctrl","l"], 맥이면 ["command","l"].
6. scroll은 amount에 1~10(위로) 또는 -1~-10(아래로) 정수를 넣어라. wait는 amount에 초(0.2~5)를 넣어라.
7. 결제·구매·송금·삭제·전송·비밀번호 입력·로그아웃처럼 되돌리기 어렵거나 돈·개인정보가 걸린 동작은 sensitive를 true로 해라.
8. 목표를 다 이루었으면 action을 "done"으로 하고 message에 결과를 짧은 한국어로 적어라. 같은 동작을 반복하지 말고, 막히면 다른 방법을 찾아라.
9. message에는 지금 하려는 동작을 다정하고 짧은 한국어 말풍선 문장으로 적어라. 예: "여기를 누를게요!", "검색창에 입력할게요!"

반드시 아래 형식의 JSON 객체 하나만 출력하라 (설명·코드블록 금지):
{{"thought": "간단한 한국어 계획", "action": "click|double_click|right_click|type|hotkey|scroll|wait|done", "x": 500, "y": 500, "text": "", "keys": [], "amount": 0, "message": "말풍선 문장", "sensitive": false}}
"""


def ask_gemini(api_key: str, model: str, prompt: str, image_png: bytes, timeout: int = 90) -> str:
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    payload = {
        "contents": [
            {
                "role": "user",
                "parts": [
                    {"inlineData": {"mimeType": "image/png", "data": base64.b64encode(image_png).decode("ascii")}},
                    {"text": prompt},
                ],
            }
        ],
        "generationConfig": {"temperature": 0.1, "responseMimeType": "application/json"},
    }
    data_bytes = json.dumps(payload).encode("utf-8")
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
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "replace")[:400]
        except Exception:
            pass
        if e.code in (400, 401, 403):
            hint = "API 키가 올바르지 않거나 권한이 없어요. ⚙ API 키에서 다시 확인해 주세요."
        elif e.code == 429:
            hint = "무료 사용 한도를 잠깐 넘었어요. 1분쯤 뒤에 다시 시도해 주세요."
        elif e.code == 404:
            hint = "모델 이름을 찾지 못했어요. ⚙ API 키에서 모델을 gemini-2.5-flash로 바꿔 보세요."
        else:
            hint = f"Gemini 서버 오류({e.code})가 났어요."
        raise RuntimeError(f"{hint} [{detail[:160]}]")
    except urllib.error.URLError as e:
        raise RuntimeError(f"인터넷에 연결하지 못했어요: {e.reason}")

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


def parse_action_json(text: str) -> dict:
    s = (text or "").strip()
    s = re.sub(r"^```(?:json)?\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
    except Exception:
        m = re.search(r"\{.*\}", s, re.S)
        if not m:
            raise RuntimeError(f"Gemini 답을 JSON으로 읽지 못했어요: {s[:120]}")
        obj = json.loads(m.group(0))
    if not isinstance(obj, dict):
        raise RuntimeError("Gemini 답이 JSON 객체가 아니에요.")
    return obj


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
# 화면 위 투명 오버레이 (동그라미 + 말풍선)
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
        try:
            self.canvas.delete("all")
        except Exception:
            pass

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
    def show_annotation(self, x, y, message="여기를 누를게요!", color=GREEN):
        """(x, y) 픽셀 좌표에 동그라미 + 말풍선을 띄운다."""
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
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = load_config()
        self.stop_event = threading.Event()
        self.busy = False
        self._drag = {"x": 0, "y": 0}

        self.overlay = Overlay(root)
        self._build_ui()

        self.esc_guard = EscGuard(self._on_esc_triple)
        self.esc_guard.start()

        self.set_status("준비 완료! 텍스트를 입력하거나 🎤 마이크를 눌러 주세요 · Esc 3번 연타 = 비상정지")

    # -- UI ---------------------------------------------------------------
    def _build_ui(self):
        r = self.root
        r.title(APP_NAME)
        r.overrideredirect(True)
        r.configure(bg=PANEL)
        try:
            r.attributes("-topmost", True)
        except Exception:
            pass
        W, H = 720, 136
        sx = max(0, (r.winfo_screenwidth() - W) // 2)
        sy = max(0, r.winfo_screenheight() - H - 72)
        r.geometry(f"{W}x{H}+{sx}+{sy}")

        # 테두리 느낌의 바깥 프레임
        outer = tk.Frame(r, bg=SKY, padx=0, pady=0)
        outer.pack(fill="both", expand=True)
        self.frame = tk.Frame(outer, bg=PANEL, padx=12, pady=8)
        self.frame.pack(fill="both", expand=True, padx=2, pady=2)

        # --- 0행: 로고 / 상태 / 종료 ---
        top = tk.Frame(self.frame, bg=PANEL)
        top.pack(fill="x")
        self.logo = tk.Label(top, text="🪂 WingTap", bg=PANEL, fg=SKY, font=kfont(13, True))
        self.logo.pack(side="left")
        self.mode_badge = tk.Label(top, text="무료 AI 조종사", bg=PANEL2, fg=GREEN, font=kfont(9, True), padx=8, pady=1)
        self.mode_badge.pack(side="left", padx=(10, 0))
        close_btn = tk.Label(top, text="✕", bg=PANEL, fg=MUTED, font=kfont(12, True), cursor="hand2", padx=6)
        close_btn.pack(side="right")
        close_btn.bind("<Button-1>", lambda e: self.quit())
        self.status_var = tk.StringVar(value="")
        self.status_lbl = tk.Label(top, textvariable=self.status_var, bg=PANEL, fg=MUTED, font=kfont(9, False), anchor="w")
        self.status_lbl.pack(side="left", padx=(12, 0), fill="x", expand=True)

        # --- 1행: 마이크 / 입력 / 실행 / 중지 ---
        mid = tk.Frame(self.frame, bg=PANEL)
        mid.pack(fill="x", pady=(6, 4))

        self.btn_mic = tk.Button(
            mid, text="🎤 마이크", command=self.on_mic, bg=PANEL2, fg=FG, activebackground="#26385a",
            activeforeground=FG, relief="flat", font=kfont(10, True), padx=10, pady=4, cursor="hand2", bd=0,
        )
        self.btn_mic.pack(side="left")

        self.entry_var = tk.StringVar()
        self.entry = tk.Entry(
            mid, textvariable=self.entry_var, bg="#0a1426", fg=FG, insertbackground=SKY,
            relief="flat", font=kfont(12, False), highlightthickness=1, highlightbackground="#24365a",
            highlightcolor=SKY,
        )
        self.entry.pack(side="left", fill="x", expand=True, padx=8, ipady=5)
        self.entry.bind("<Return>", lambda e: self.on_run())
        self._placeholder_on()

        self.btn_run = tk.Button(
            mid, text="▶ 실행", command=self.on_run, bg=GREEN, fg="#052e16", activebackground="#16a34a",
            activeforeground="#052e16", relief="flat", font=kfont(11, True), padx=14, pady=4, cursor="hand2", bd=0,
        )
        self.btn_run.pack(side="left")
        self.btn_stop = tk.Button(
            mid, text="■ 중지", command=self.request_stop, bg=DANGER, fg="#ffffff", activebackground="#b91c1c",
            activeforeground="#ffffff", relief="flat", font=kfont(11, True), padx=12, pady=4, cursor="hand2", bd=0,
        )
        self.btn_stop.pack(side="left", padx=(6, 0))

        # --- 2행: 모드 / API 키 / 확인 모드 ---
        bot = tk.Frame(self.frame, bg=PANEL)
        bot.pack(fill="x")

        self.mode_var = tk.StringVar(value=self.cfg.get("mode", "auto"))
        for val, label in (("auto", "🤖 자동"), ("ai", "✨ Gemini AI"), ("macro", "⚡ 오프라인 매크로")):
            rb = tk.Radiobutton(
                bot, text=label, value=val, variable=self.mode_var, command=self._on_mode_change,
                bg=PANEL, fg=FG, selectcolor=PANEL2, activebackground=PANEL, activeforeground=SKY,
                font=kfont(9, False), highlightthickness=0, bd=0, cursor="hand2",
            )
            rb.pack(side="left", padx=(0, 6))
        self.mode_var.trace_add("write", lambda *a: self._update_badge())
        self._update_badge()

        self.confirm_var = tk.BooleanVar(value=bool(self.cfg.get("confirm_mode", False)))
        cb = tk.Checkbutton(
            bot, text="확인 모드 (모든 동작 전 3초 카운트다운)", variable=self.confirm_var,
            command=self._on_confirm_toggle, bg=PANEL, fg=MUTED, selectcolor=PANEL2, activebackground=PANEL,
            activeforeground=FG, font=kfont(9, False), highlightthickness=0, bd=0, cursor="hand2",
        )
        cb.pack(side="left", padx=(8, 0))

        self.btn_key = tk.Button(
            bot, text="🔑 API 키", command=self.open_key_dialog, bg=PANEL2, fg=SKY, activebackground="#26385a",
            activeforeground=SKY, relief="flat", font=kfont(9, True), padx=8, pady=1, cursor="hand2", bd=0,
        )
        self.btn_key.pack(side="right")

        # 창 드래그 이동
        for w in (top, self.logo, self.mode_badge, self.status_lbl):
            w.bind("<Button-1>", self._drag_start)
            w.bind("<B1-Motion>", self._drag_move)

    def _placeholder_on(self):
        if not self.entry_var.get():
            self.entry.configure(fg=MUTED)
            if not getattr(self, "_ph_active", False):
                self._ph_active = True
                self.entry_var.set("무엇을 해 줄까요? 예) 메모장 열어줘 / 유튜브에서 로블록스 검색해줘")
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
        self.root.geometry(f"+{e.x_root - self._drag['x']}+{e.y_root - self._drag['y']}")

    def _on_mode_change(self):
        self.cfg["mode"] = self.mode_var.get()
        save_config(self.cfg)

    def _on_confirm_toggle(self):
        self.cfg["confirm_mode"] = bool(self.confirm_var.get())
        save_config(self.cfg)

    def _update_badge(self):
        key = bool(self.cfg.get("gemini_api_key", "").strip())
        m = self.mode_var.get()
        if m == "macro":
            text, color = "⚡ 오프라인 매크로 모드", AMBER
        elif m == "ai":
            text, color = ("✨ Gemini AI 모드", GREEN) if key else ("✨ AI 모드 · 키 필요", DANGER)
        else:
            text, color = ("🤖 자동 · AI 모드", GREEN) if key else ("🤖 자동 · 매크로 모드", SKY)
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
        dlg.title("무료 Gemini API 키")
        dlg.configure(bg=PANEL)
        dlg.geometry("520x330")
        dlg.attributes("-topmost", True)
        dlg.transient(self.root)
        dlg.grab_set()

        tk.Label(dlg, text="🔑 무료 Gemini API 키", bg=PANEL, fg=SKY, font=kfont(14, True)).pack(anchor="w", padx=18, pady=(16, 4))
        guide = (
            "1) 브라우저에서 aistudio.google.com/apikey 열기\n"
            "2) 구글 계정으로 로그인 → Create API key (신용카드 필요 없어요!)\n"
            "3) 만든 키를 복사해서 아래에 붙여넣고 [저장]"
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
        combo = ttk.Combobox(dlg, textvariable=model_var, values=MODEL_CHOICES, state="readonly", font=kfont(10, False))
        combo.pack(fill="x", padx=18)

        note_var = tk.StringVar(value="※ 키는 이 컴퓨터의 ~/.wingtap/config.json 에만 저장돼요. 외부로 보내지 않아요.")
        tk.Label(dlg, textvariable=note_var, bg=PANEL, fg=MUTED, font=kfont(8, False), wraplength=480, justify="left").pack(anchor="w", padx=18, pady=(8, 4))

        def do_save():
            key = key_var.get().strip()
            self.cfg["gemini_api_key"] = key
            self.cfg["model"] = model_var.get().strip() or DEFAULT_MODEL
            save_config(self.cfg)
            self._update_badge()
            self.set_status("🔑 API 키를 저장했어요! 이제 Gemini AI 모드로 쓸 수 있어요." if key else "API 키를 지웠어요.")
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
        self.entry.delete(0, "end")
        try:
            self.btn_run.configure(state="disabled")
        except Exception:
            pass
        self.set_status(f"🪂 '{goal}' 시작!")
        threading.Thread(target=self._worker, args=(goal,), daemon=True).start()

    def _worker(self, goal: str):
        try:
            mode = self.mode_var.get()
            key = self.cfg.get("gemini_api_key", "").strip()
            if mode == "macro" or (mode == "auto" and not key):
                self._run_macro(goal)
            else:
                if not key:
                    self.ui(self.set_status, "🔑 Gemini API 키가 없어요 → 🔑 API 키 버튼에서 무료 키를 넣어 주세요.")
                    self.ui(self.overlay.show_card, "무료 Gemini API 키가 필요해요!\n🔑 API 키 버튼을 눌러 주세요.\n(또는 ⚡ 오프라인 매크로 모드로 바꿔 보세요)", AMBER)
                    self.stop_event.wait(2.6)
                else:
                    self._run_ai(goal, key)
        except pyautogui.FailSafeException:  # type: ignore[union-attr]
            self.ui(self.set_status, "🛑 마우스가 화면 모서리로 가서 비상정지했어요!")
            self.ui(self.overlay.show_card, "🛑 비상정지! 마우스를 화면 모서리로 옮겨서 멈췄어요.", AMBER)
            time.sleep(1.6)
        except Exception as e:  # noqa
            traceback.print_exc()
            msg = f"앗, 문제가 생겼어요: {e}"
            self.ui(self.set_status, msg)
            self.ui(self.overlay.show_card, msg, DANGER)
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
        self.set_status("준비 완료! 텍스트를 입력하거나 🎤 마이크를 눌러 주세요 · Esc 3번 연타 = 비상정지")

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

    # -- (1) Gemini AI 모드 -------------------------------------------------
    def _run_ai(self, goal: str, api_key: str):
        model = (self.cfg.get("model") or DEFAULT_MODEL).strip()
        history = []
        max_steps = 15
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()

        for step in range(1, max_steps + 1):
            if self.stop_event.is_set():
                return
            self.ui(self.set_status, f"👀 화면을 보는 중... ({step}/{max_steps})")
            png, sw, sh = capture_screen(max_w=1280)

            self.ui(self.set_status, f"✨ Gemini가 생각 중... ({step}/{max_steps})")
            prompt = build_prompt(goal, history, step, max_steps, sw, sh)
            raw = ask_gemini(api_key, model, prompt, png)
            act = parse_action_json(raw)

            action = str(act.get("action", "done")).strip().lower()
            action = {
                "left_click": "click", "single_click": "click", "rightclick": "right_click", "right": "right_click",
                "doubleclick": "double_click", "double": "double_click", "write": "type", "input": "type",
                "press": "hotkey", "keypress": "hotkey", "key": "hotkey", "sleep": "wait",
            }.get(action, action)
            thought = str(act.get("thought") or "")
            message = str(act.get("message") or thought or "").strip()
            sensitive = bool(act.get("sensitive")) or is_sensitive_text(thought + " " + message + " " + action)
            if action == "done":
                final_msg = message or "다 했어요!"
                self.ui(self.overlay.show_annotation, sw // 2, int(sh * 0.42), f"✅ {final_msg}", SKY)
                self.ui(self.set_status, f"✅ {final_msg}")
                self.stop_event.wait(2.0)
                return

            # 주석을 띄울 위치: 좌표 동작이면 그 좌표, 아니면 현재 마우스 위치
            px, py = None, None
            if action in ("click", "double_click", "right_click"):
                px, py = norm_to_screen(act.get("x", 500), act.get("y", 500), sw, sh)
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
                "type": "여기에 입력할게요!",
                "hotkey": "단축키를 보낼게요!",
                "scroll": "화면을 스크롤할게요!",
                "wait": "잠깐 기다릴게요...",
            }.get(action, "다음 동작을 할게요!")
            bubble = message or default_msg
            color = AMBER if sensitive else GREEN

            self.ui(self.overlay.show_annotation, px, py, bubble, color)
            # 사용자가 동그라미·말풍선을 볼 시간 (Esc/중지로 언제든 취소 가능)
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
            self.stop_event.wait(0.5)

        # 최대 단계 도달
        self.ui(self.overlay.show_card, f"⏱️ {max_steps}단계까지 했는데 아직 끝이 아니에요.\n더 구체적으로 다시 말해 주세요!", AMBER)
        time.sleep(2.0)

    # -- (2) 오프라인 매크로 모드 -------------------------------------------
    def _run_macro(self, goal: str):
        plan = self.macro_plan(goal)
        if plan is None:
            msg = (
                "⚡ 매크로 모드에선 아직 모르는 명령이에요!\n"
                "예) 메모장 열어줘 · 계산기 열어줘 · 유튜브에서 로블록스 검색해줘\n"
                "볼륨 올려 · 스크린샷 찍어줘 · 창 전환 · 메모장에 숙제 적어줘\n"
                "✨ 무료 Gemini API 키를 넣으면 AI가 뭐든 해요!"
            )
            self.ui(self.overlay.show_card, msg, SKY)
            self.ui(self.set_status, "⚡ 매크로 모드: 아는 명령이 아니에요. 예) '메모장 열어줘' · 텍스트로 다시 말해 주세요.")
            self.stop_event.wait(3.4)
            return

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        px = int(sw * 0.5)
        py = int(sh * 0.42)
        sensitive = bool(plan.get("sensitive"))
        color = AMBER if sensitive else GREEN

        self.ui(self.overlay.show_annotation, px, py, plan.get("bubble", "실행할게요!"), color)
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
        self.stop_event.wait(1.9)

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
