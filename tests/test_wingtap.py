#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WingTap (PC용) 단위 테스트 — Tk/네트워크 없이 돌아가도록 가짜 캔버스·시계·pyautogui를 쓴다."""
import io
import json
import sys
import tempfile
import threading
import types
import unittest
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wingtap  # noqa: E402


# ---------------------------------------------------------------------------
# 가짜 위젯 / 시계 / pyautogui
# ---------------------------------------------------------------------------
class FakeClock:
    def __init__(self):
        self.now = 0.0  # ms

    def perf_counter(self):
        return self.now / 1000.0


class FakeWin:
    def __init__(self, clock):
        self.clock = clock
        self.jobs = {}
        self.seq = 0

    def after(self, ms, fn):
        self.seq += 1
        self.jobs[self.seq] = (self.clock.now + float(ms), fn)
        return self.seq

    def after_cancel(self, jid):
        self.jobs.pop(jid, None)

    def run_all(self, max_steps=20000):
        n = 0
        while self.jobs and n < max_steps:
            jid = min(self.jobs, key=lambda k: (self.jobs[k][0], k))
            due, fn = self.jobs.pop(jid)
            self.clock.now = max(self.clock.now, due)
            fn()
            n += 1
        return n


class FakeCanvas:
    def __init__(self):
        self.items = {}
        self.seq = 0
        self.created = []  # (kind, kw)

    def _add(self, kind, args, kw):
        self.seq += 1
        tags = list(kw.get("tags", ()) or ())
        it = {"id": self.seq, "kind": kind, "coords": list(args), "kw": dict(kw), "tags": tags}
        self.items[self.seq] = it
        self.created.append((kind, dict(kw)))
        return self.seq

    def create_oval(self, *a, **kw):
        return self._add("oval", a, kw)

    def create_polygon(self, *a, **kw):
        if len(a) == 1 and isinstance(a[0], (list, tuple)):
            a = tuple(a[0])
        return self._add("polygon", a, kw)

    def create_line(self, *a, **kw):
        return self._add("line", a, kw)

    def create_text(self, *a, **kw):
        return self._add("text", a, kw)

    def delete(self, *tags):
        if tags == ("all",):
            self.items.clear()
            return
        for t in tags:
            for iid in [k for k, it in self.items.items() if it["id"] == t or t in it["tags"]]:
                self.items.pop(iid, None)

    def coords(self, iid, *a):
        if iid not in self.items:
            raise RuntimeError("no item")
        self.items[iid]["coords"] = list(a)

    def itemconfigure(self, iid, **kw):
        if iid not in self.items:
            raise RuntimeError("no item")
        self.items[iid]["kw"].update(kw)

    def tag_raise(self, *tags):
        pass

    def tag_lower(self, *tags):
        pass

    def items_with(self, tag):
        return [it for it in self.items.values() if tag in it["tags"]]


class FakePyAutoGUI:
    def __init__(self):
        self.calls = []

    def moveTo(self, x, y, duration=0.0):
        self.calls.append(("moveTo", x, y, duration))

    def dragTo(self, x, y, duration=0.0, button="left"):
        self.calls.append(("dragTo", x, y, duration, button))

    def click(self, x, y):
        self.calls.append(("click", x, y))

    def doubleClick(self, x, y, interval=0.1):
        self.calls.append(("doubleClick", x, y))

    def rightClick(self, x, y):
        self.calls.append(("rightClick", x, y))

    def scroll(self, amt):
        self.calls.append(("scroll", amt))

    def hotkey(self, *keys):
        self.calls.append(("hotkey",) + keys)


def make_overlay():
    ov = wingtap.Overlay.__new__(wingtap.Overlay)
    ov.sw, ov.sh = 1000, 800
    ov.canvas = FakeCanvas()
    clock = FakeClock()
    ov.win = FakeWin(clock)
    ov._ai_x, ov._ai_y = 500.0, 440.0
    ov._ai_anim_job = None
    ov._ai_gen = 0
    ov.cursor_color = wingtap.CURSOR_GLOW
    ov.cursor_speed = 1.0
    ov.show = lambda: None
    ov.hide = lambda: None
    return ov, clock


class TimePatch:
    """wingtap.time.perf_counter 를 가짜 시계로 바꿔 끼운다."""

    def __init__(self, clock):
        self.clock = clock
        self.orig = None

    def __enter__(self):
        self.orig = wingtap.time
        wingtap.time = types.SimpleNamespace(perf_counter=self.clock.perf_counter)
        return self

    def __exit__(self, *exc):
        wingtap.time = self.orig


# ---------------------------------------------------------------------------
# 1. AI 커서 애니메이션 수학
# ---------------------------------------------------------------------------
class CursorMathTest(unittest.TestCase):
    def test_ease_in_out_cubic(self):
        e = wingtap.ease_in_out_cubic
        self.assertAlmostEqual(e(0.0), 0.0)
        self.assertAlmostEqual(e(0.5), 0.5)
        self.assertAlmostEqual(e(1.0), 1.0)
        self.assertLess(e(0.2), 0.2)
        self.assertGreater(e(0.8), 0.8)
        # 단조 증가
        prev = -1.0
        for i in range(21):
            v = e(i / 20.0)
            self.assertGreaterEqual(v, prev)
            prev = v

    def test_cursor_point_endpoints_and_mid(self):
        self.assertEqual(wingtap.cursor_point(0, 0, 100, 200, 0.0), (0.0, 0.0))
        self.assertEqual(wingtap.cursor_point(0, 0, 100, 200, 1.0), (100.0, 200.0))
        mx, my = wingtap.cursor_point(0, 0, 100, 200, 0.5)
        self.assertAlmostEqual(mx, 50.0)
        self.assertAlmostEqual(my, 100.0)

    def test_fly_duration_scales_with_distance_and_is_bounded(self):
        near = wingtap.fly_duration_ms(0, 0, 10, 10)
        far = wingtap.fly_duration_ms(0, 0, 900, 700)
        self.assertLess(near, far)
        self.assertGreaterEqual(near, 360)
        self.assertLessEqual(far, 680)

    def test_arrow_points_tip_at_target(self):
        pts = wingtap.arrow_points(120, 240, 1.0)
        self.assertEqual(len(pts), 8)
        self.assertAlmostEqual(pts[0], 120.0)
        self.assertAlmostEqual(pts[1], 240.0)
        pts2 = wingtap.arrow_points(120, 240, 0.5)
        self.assertAlmostEqual(pts2[2], 120 + 26 * 0.5)


# ---------------------------------------------------------------------------
# 2. Overlay AI 커서 (빛나는 화살표 + 클릭 리플 + 드래그 궤적)
# ---------------------------------------------------------------------------
class OverlayCursorTest(unittest.TestCase):
    def test_fly_cursor_animates_smoothly_to_target(self):
        ov, clock = make_overlay()
        calls = []
        orig = ov._draw_ai_cursor

        def spy(x=None, y=None, scale=1.0):
            calls.append((x, y))
            return orig(x, y, scale)

        ov._draw_ai_cursor = spy
        done = {"n": 0}
        with TimePatch(clock):
            ov.fly_cursor(300, 200, duration_ms=200, done=lambda: done.__setitem__("n", done["n"] + 1))
            ov.win.run_all()
        self.assertEqual(done["n"], 1)
        self.assertGreaterEqual(len(calls), 6)  # 여러 프레임에 걸쳐 부드럽게 이동
        self.assertAlmostEqual(ov._ai_x, 300.0, places=2)
        self.assertAlmostEqual(ov._ai_y, 200.0, places=2)
        # 출발 -> 중간 -> 도착 순서로 움직인다
        self.assertAlmostEqual(calls[0][0], 500.0, places=1)
        self.assertAlmostEqual(calls[0][1], 440.0, places=1)
        mid_x, mid_y = calls[len(calls) // 2]
        self.assertLess(mid_x, 500.0)
        self.assertGreater(mid_x, 300.0)
        self.assertLess(mid_y, 440.0)
        self.assertGreater(mid_y, 200.0)
        # 마지막 화살표 꼭짓점이 도착점을 가리킨다
        arrows = ov.canvas.items_with("aicursor_arrow")
        self.assertTrue(arrows)
        coords = arrows[-1]["coords"]
        self.assertAlmostEqual(coords[0], 300.0, places=2)
        self.assertAlmostEqual(coords[1], 200.0, places=2)

    def test_click_plays_ripple_and_cleans_up(self):
        ov, clock = make_overlay()
        ripple_seen = {"count": 0, "items": 0}
        orig_oval = ov.canvas.create_oval

        def spy_oval(*a, **kw):
            if "airipple" in (kw.get("tags") or ()):
                ripple_seen["count"] += 1
            return orig_oval(*a, **kw)

        ov.canvas.create_oval = spy_oval
        with TimePatch(clock):
            ov._start_ai_cursor(300, 200, action="click")
            # 비행 중에는 아직 리플이 없다가, 도착하면 퍼진다
            self.assertEqual(ripple_seen["count"], 0)
            ov.win.run_all()
            ripple_seen["items"] = len(ov.canvas.items_with("airipple"))
        self.assertGreaterEqual(ripple_seen["count"], 2)  # 링 2겹
        self.assertEqual(ripple_seen["items"], 0)  # 애니메이션 후 정리됨
        self.assertAlmostEqual(ov._ai_x, 300.0, places=2)
        self.assertAlmostEqual(ov._ai_y, 200.0, places=2)

    def test_double_click_ripples_more(self):
        ov, clock = make_overlay()
        n = {"v": 0}
        orig = ov._ripple_ring

        def spy(x, y, delay_ms=0, max_r=46.0, duration_ms=560):
            n["v"] += 1
            return orig(x, y, delay_ms, max_r, duration_ms)

        ov._ripple_ring = spy
        with TimePatch(clock):
            ov._start_ai_cursor(400, 300, action="double_click")
            ov.win.run_all()
        self.assertGreaterEqual(n["v"], 3)

    def test_drag_draws_trail_and_ends_at_target(self):
        ov, clock = make_overlay()
        trail_seen = {"v": False}
        orig_line = ov.canvas.create_line

        def spy_line(*a, **kw):
            if "aitrail" in (kw.get("tags") or ()):
                trail_seen["v"] = True
            return orig_line(*a, **kw)

        ov.canvas.create_line = spy_line
        with TimePatch(clock):
            ov._start_ai_cursor(100, 100, x2=400, y2=300, action="drag")
            ov.win.run_all()
        self.assertTrue(trail_seen["v"])
        self.assertAlmostEqual(ov._ai_x, 400.0, places=2)
        self.assertAlmostEqual(ov._ai_y, 300.0, places=2)

    def test_move_flies_and_ripples(self):
        ov, clock = make_overlay()
        with TimePatch(clock):
            ov._start_ai_cursor(250, 350, action="move")
            ov.win.run_all()
        self.assertAlmostEqual(ov._ai_x, 250.0, places=2)
        self.assertAlmostEqual(ov._ai_y, 350.0, places=2)

    def test_clear_cancels_animation(self):
        ov, clock = make_overlay()
        with TimePatch(clock):
            ov.fly_cursor(100, 100, duration_ms=500)
            # 첫 프레임만 진행
            jid = min(ov.win.jobs, key=lambda k: ov.win.jobs[k][0])
            due, fn = ov.win.jobs.pop(jid)
            clock.now = max(clock.now, due)
            fn()
            before_x = ov._ai_x
            ov.clear()
            self.assertIsNone(ov._ai_anim_job)
            ov.win.run_all()
            self.assertEqual(ov._ai_x, before_x)  # clear 뒤에는 더 움직이지 않는다

    def test_show_annotation_draws_cursor(self):
        ov, clock = make_overlay()
        with TimePatch(clock):
            ov.show_annotation(300, 200, "여기를 누를게요!", wingtap.GREEN, "click", None, None)
            self.assertTrue(ov.canvas.items_with("aicursor_arrow"))
            self.assertTrue(ov.canvas.items_with("aicursor_glow"))
            ov.win.run_all()
        arrow = ov.canvas.items_with("aicursor_arrow")[-1]["coords"]
        self.assertAlmostEqual(arrow[0], 300.0, places=1)
        self.assertAlmostEqual(arrow[1], 200.0, places=1)

    def test_cursor_style_color_and_speed(self):
        ov, clock = make_overlay()
        ov.set_cursor_style("#a78bfa", 2.0)
        self.assertEqual(ov._glow(), "#a78bfa")
        self.assertAlmostEqual(ov._cursor_speed(), 2.0)
        ov.set_cursor_style(None, 99)
        self.assertAlmostEqual(ov._cursor_speed(), 3.0)  # 상한
        ov.set_cursor_style("not-a-color-if-blank", None)
        # 빈 문자열은 무시, 일반 문자열은 그대로 저장
        self.assertEqual(ov._glow(), "not-a-color-if-blank")
        # 색상이 커서 글로우에 반영되는지
        ov.set_cursor_style("#22c55e", 1.0)
        with TimePatch(clock):
            ov._draw_ai_cursor(100, 100, 1.0)
        glows = ov.canvas.items_with("aicursor_glow")
        self.assertTrue(any(it["kw"].get("fill") == "#22c55e" for it in glows))


# ---------------------------------------------------------------------------
# 3. Gemini 호출 — AQ. 키 지원 (x-goog-api-key 헤더, 쿼리스트링 없음)
# ---------------------------------------------------------------------------
class GeminiHeaderTest(unittest.TestCase):
    def test_ask_gemini_uses_x_goog_api_key_header(self):
        captured = {}

        class FakeResp:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return json.dumps({"candidates": [{"content": {"parts": [{"text": "안녕!"}]}}]}).encode("utf-8")

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = dict(req.headers)
            captured["data"] = req.data
            return FakeResp()

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_gemini("  AQ.test-key-123  ", "gemini-3.8-flash", "hello", b"pngbytes")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, "안녕!")
        self.assertNotIn("?key=", captured["url"])
        self.assertNotIn("key=", captured["url"])
        self.assertTrue(captured["url"].endswith(":generateContent"))
        headers = {k.lower(): v for k, v in captured["headers"].items()}
        self.assertEqual(headers.get("x-goog-api-key"), "AQ.test-key-123")
        body = json.loads(captured["data"].decode("utf-8"))
        texts = [p.get("text") for p in body["contents"][0]["parts"] if "text" in p]
        self.assertIn("hello", texts)


# ---------------------------------------------------------------------------
# 3-a. Gemini 2026-12 현역 모델(3.8-flash) + 구모델 마이그레이션 · 404 폴백
# ---------------------------------------------------------------------------
class GeminiModelMigrationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_cfg = wingtap.CONFIG_PATH
        self.orig_dir = wingtap.APP_DIR
        wingtap.APP_DIR = Path(self.tmp.name)
        wingtap.CONFIG_PATH = Path(self.tmp.name) / "config.json"

    def tearDown(self):
        wingtap.CONFIG_PATH = self.orig_cfg
        wingtap.APP_DIR = self.orig_dir
        self.tmp.cleanup()

    def test_default_model_and_choices_are_current_stable_models(self):
        self.assertEqual(wingtap.DEFAULT_MODEL, "gemini-3.8-flash")
        self.assertEqual(
            wingtap.MODEL_CHOICES,
            ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"],
        )
        self.assertEqual(wingtap.GEMINI_FALLBACK_MODELS, wingtap.MODEL_CHOICES)
        self.assertTrue(wingtap.is_retired_model("gemini-2.5-flash"))
        self.assertTrue(wingtap.is_retired_model("gemini-2.0-flash"))
        self.assertTrue(wingtap.is_retired_model("gemini-1.5-flash"))
        self.assertTrue(wingtap.is_retired_model(""))
        self.assertFalse(wingtap.is_retired_model("gemini-3.8-flash"))
        self.assertFalse(wingtap.is_retired_model("gemini-3.6-flash"))
        self.assertFalse(wingtap.is_retired_model("gemini-3.5-flash-lite"))

    def test_load_config_migrates_retired_models_to_3_8_flash(self):
        for old in ("gemini-2.5-flash", "gemini-2.5-flash-lite", "gemini-2.0-flash", "gemini-1.5-flash", ""):
            wingtap.CONFIG_PATH.write_text(
                json.dumps({"gemini_api_key": "AQ.key", "model": old}), encoding="utf-8"
            )
            cfg = wingtap.load_config()
            self.assertEqual(cfg["model"], "gemini-3.8-flash", old)
            self.assertEqual(cfg["gemini_api_key"], "AQ.key")
            saved = json.loads(wingtap.CONFIG_PATH.read_text(encoding="utf-8"))
            self.assertEqual(saved["model"], "gemini-3.8-flash", old)

    def test_load_config_keeps_current_model_untouched(self):
        wingtap.CONFIG_PATH.write_text(json.dumps({"model": "gemini-3.6-flash"}), encoding="utf-8")
        cfg = wingtap.load_config()
        self.assertEqual(cfg["model"], "gemini-3.6-flash")

    def test_ask_gemini_falls_back_on_404_in_model_order(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            m = req.full_url.split("/models/")[1].split(":")[0]
            seen.append(m)
            if m in ("gemini-3.8-flash", "gemini-3.6-flash"):
                raise urllib.error.HTTPError(
                    req.full_url, 404, "Not Found", {},
                    io.BytesIO(json.dumps({
                        "error": {"code": 404, "status": "NOT_FOUND",
                                  "message": f"models/{m} is not found for API version v1beta, or is not supported for generateContent."}
                    }).encode("utf-8")),
                )
            return FakeHTTPResponse({"candidates": [{"content": {"parts": [{"text": "{\"done\": true}"}]}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_gemini("AQ.gemini-key", "gemini-3.8-flash", "hello")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, '{"done": true}')
        self.assertEqual(seen, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"])

    def test_ask_gemini_retired_model_request_falls_back_to_3_8_flash(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            m = req.full_url.split("/models/")[1].split(":")[0]
            seen.append(m)
            if m == "gemini-2.5-flash":
                raise urllib.error.HTTPError(
                    req.full_url, 404, "Not Found", {},
                    io.BytesIO(b'{"error":{"code":404,"status":"NOT_FOUND","message":"models/gemini-2.5-flash is not found"}}'),
                )
            return FakeHTTPResponse({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_gemini("AQ.gemini-key", "gemini-2.5-flash", "hello")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, "ok")
        self.assertEqual(seen, ["gemini-2.5-flash", "gemini-3.8-flash"])

    def test_ask_gemini_raises_after_all_models_404(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            m = req.full_url.split("/models/")[1].split(":")[0]
            seen.append(m)
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", {},
                io.BytesIO(b'{"error":{"code":404,"status":"NOT_FOUND","message":"model not found"}}'),
            )

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            with self.assertRaises(RuntimeError) as ctx:
                wingtap.ask_gemini("AQ.gemini-key", "gemini-3.8-flash", "hello")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(seen, ["gemini-3.8-flash", "gemini-3.6-flash", "gemini-3.5-flash-lite"])
        msg = str(ctx.exception)
        self.assertIn("모델", msg)
        self.assertIn("gemini-3.8-flash", msg)

    def test_ask_gemini_401_does_not_fall_back(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            seen.append(req.full_url)
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {},
                io.BytesIO(b'{"error":{"code":401,"message":"API key not valid"}}'),
            )

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            with self.assertRaises(RuntimeError) as ctx:
                wingtap.ask_gemini("AQ.bad-key", "gemini-3.8-flash", "hello")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(len(seen), 1)
        self.assertIn("API 키", str(ctx.exception))


# ---------------------------------------------------------------------------
# 3-b. Groq API 자동 지원 (gsk_ 키 → Groq / 그 외 → Gemini)
# ---------------------------------------------------------------------------
class FakeHTTPResponse:
    def __init__(self, payload: dict):
        self._data = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self._data


def tiny_png(color=(56, 189, 248)) -> bytes:
    from PIL import Image as PILImage

    buf = io.BytesIO()
    PILImage.new("RGB", (8, 8), color).save(buf, format="PNG")
    return buf.getvalue()


class GroqKeyRoutingTest(unittest.TestCase):
    def test_key_engine_detection(self):
        self.assertTrue(wingtap.is_groq_key("gsk_abc123"))
        self.assertTrue(wingtap.is_groq_key("  gsk_abc123  "))
        self.assertFalse(wingtap.is_groq_key("AIzaSyTest"))
        self.assertFalse(wingtap.is_groq_key("AQ.test-key-123"))
        self.assertFalse(wingtap.is_groq_key(""))
        self.assertTrue(wingtap.is_openrouter_key("sk-or-v1-abc"))
        self.assertFalse(wingtap.is_openrouter_key("sk-proj-abc"))
        self.assertTrue(wingtap.is_openai_key("sk-proj-abc"))
        self.assertTrue(wingtap.is_openai_key("sk-abc"))
        self.assertFalse(wingtap.is_openai_key("sk-or-v1-abc"))
        self.assertFalse(wingtap.is_openai_key("sk-ant-api03-abc"))
        self.assertEqual(wingtap.api_engine("gsk_abc123"), "Groq")
        self.assertEqual(wingtap.api_engine("sk-or-v1-abc"), "OpenRouter")
        self.assertEqual(wingtap.api_engine("sk-proj-abc"), "OpenAI")
        self.assertEqual(wingtap.api_engine("sk-ant-api03-abc"), "Gemini")  # sk-ant-는 OpenAI로 잡지 않는다
        self.assertEqual(wingtap.api_engine("AQ.test-key-123"), "Gemini")
        self.assertEqual(wingtap.api_engine("AIzaSyTest"), "Gemini")
        self.assertEqual(wingtap.api_engine(""), "Gemini")

    def test_ask_ai_gsk_key_calls_groq_vision_chat_completions(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            captured["data"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse({
                "choices": [{"message": {"role": "assistant", "content": '{"action":"click","x":10,"y":20}'}, "finish_reason": "stop"}]
            })

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("  gsk_test-key  ", "gemini-3.8-flash", "화면을 봐", tiny_png())
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertIn('"action":"click"', out)
        self.assertEqual(captured["url"], "https://api.groq.com/openai/v1/chat/completions")
        self.assertEqual(captured["headers"].get("authorization"), "Bearer gsk_test-key")
        self.assertNotIn("x-goog-api-key", captured["headers"])
        body = captured["data"]
        self.assertEqual(body["model"], "qwen/qwen3.8-27b")
        self.assertEqual(body["response_format"], {"type": "json_object"})
        content = body["messages"][0]["content"]
        self.assertIsInstance(content, list)
        self.assertEqual(content[0]["type"], "text")
        self.assertIn("화면을 봐", content[0]["text"])
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_ask_groq_text_uses_text_model_without_image(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["data"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse({"choices": [{"message": {"content": "안녕! 나는 Groq이야"}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("gsk_text-key", "gemini-3.8-flash", "간단히 인사해")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, "안녕! 나는 Groq이야")
        body = captured["data"]
        self.assertEqual(body["model"], wingtap.GROQ_TEXT_MODEL)
        self.assertEqual(body["messages"][0]["content"], "간단히 인사해")
        self.assertNotIn("response_format", body)

    def test_ask_groq_text_falls_back_to_next_model_on_model_not_found(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            body = json.loads(req.data.decode("utf-8"))
            seen.append(body["model"])
            if len(seen) == 1:
                raise urllib.error.HTTPError(
                    wingtap.GROQ_API_URL, 404, "Not Found", {},
                    io.BytesIO(json.dumps({"error": {"message": "model_not_found: The model does not exist"}}).encode("utf-8")),
                )
            return FakeHTTPResponse({"choices": [{"message": {"content": "ok"}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_groq("gsk_key", "hello")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, "ok")
        self.assertEqual(seen, [wingtap.GROQ_TEXT_MODEL, wingtap.GROQ_TEXT_FALLBACK_MODELS[0]])

    def test_ask_ai_gemini_key_still_uses_gemini(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            captured["data"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse({"candidates": [{"content": {"parts": [{"text": '{"done": true}'}]}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("AQ.gemini-key", "gemini-3.8-flash", "hello", b"pngbytes")
            out_text = wingtap.ask_ai("AIzaGeminiKey", "gemini-3.8-flash", "hello only")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, '{"done": true}')
        self.assertEqual(out_text, '{"done": true}')
        self.assertIn("generativelanguage.googleapis.com", captured["url"])
        self.assertEqual(captured["headers"].get("x-goog-api-key"), "AIzaGeminiKey")
        self.assertEqual(captured["data"]["contents"][0]["parts"], [{"text": "hello only"}])

    def test_ask_ai_openrouter_uses_openrouter_url_and_vision_model(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            captured["data"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse({"choices": [{"message": {"content": '{"action":"click","x":1,"y":2}'}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("  sk-or-v1-test  ", "gemini-3.8-flash", "화면을 봐", tiny_png())
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertIn('"action":"click"', out)
        self.assertEqual(captured["url"], "https://openrouter.ai/api/v1/chat/completions")
        self.assertEqual(captured["headers"].get("authorization"), "Bearer sk-or-v1-test")
        self.assertNotIn("x-goog-api-key", captured["headers"])
        body = captured["data"]
        self.assertEqual(body["model"], wingtap.OPENROUTER_VISION_MODELS[0])
        self.assertEqual(body["model"], "google/gemini-2.5-flash")
        self.assertNotIn("response_format", body)
        content = body["messages"][0]["content"]
        self.assertEqual(content[1]["type"], "image_url")
        self.assertTrue(content[1]["image_url"]["url"].startswith("data:image/jpeg;base64,"))

    def test_ask_ai_openrouter_falls_back_on_402_and_404_and_text_uses_text_models(self):
        seen = []

        def fake_urlopen(req, timeout=0):
            body = json.loads(req.data.decode("utf-8"))
            seen.append(body["model"])
            if len(seen) == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 402, "Payment Required", {},
                    io.BytesIO(b'{"error":{"message":"Insufficient credits"}}'),
                )
            if len(seen) == 2:
                raise urllib.error.HTTPError(
                    req.full_url, 404, "Not Found", {},
                    io.BytesIO(b'{"error":{"message":"model not found"}}'),
                )
            return FakeHTTPResponse({"choices": [{"message": {"content": "ok"}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("sk-or-v1-key", "gemini-3.8-flash", "인사해")
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, "ok")
        self.assertEqual(seen, wingtap.OPENROUTER_TEXT_MODELS)
        self.assertEqual(seen, ["google/gemini-2.5-flash", "openai/gpt-4o-mini", "qwen/qwen3-vl-8b-instruct:free"])

    def test_ask_ai_openai_uses_openai_url_and_gpt4o_mini(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            captured["data"] = json.loads(req.data.decode("utf-8"))
            return FakeHTTPResponse({"choices": [{"message": {"content": '{"done": true}'}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("  sk-proj-test  ", "gemini-3.8-flash", "화면을 봐", tiny_png())
        finally:
            wingtap.urllib.request.urlopen = orig

        self.assertEqual(out, '{"done": true}')
        self.assertEqual(captured["url"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(captured["headers"].get("authorization"), "Bearer sk-proj-test")
        self.assertEqual(captured["data"]["model"], "gpt-4o-mini")
        self.assertEqual(captured["data"]["response_format"], {"type": "json_object"})
        content = captured["data"]["messages"][0]["content"]
        self.assertEqual(content[1]["type"], "image_url")

    def test_ask_ai_401_raises_key_hint(self):
        def fake_urlopen(req, timeout=0):
            raise urllib.error.HTTPError(
                wingtap.GROQ_API_URL, 401, "Unauthorized", {},
                io.BytesIO(b'{"error":{"message":"Invalid API Key"}}'),
            )

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            with self.assertRaises(RuntimeError) as ctx:
                wingtap.ask_ai("gsk_bad", "gemini-3.8-flash", "hi", b"png")
        finally:
            wingtap.urllib.request.urlopen = orig
        self.assertIn("API 키", str(ctx.exception))


# ---------------------------------------------------------------------------
# 4. 복합 명령 분리 / 오프라인 파서
# ---------------------------------------------------------------------------
class CompoundAndMacroTest(unittest.TestCase):
    def test_split_compound_cases(self):
        sp = wingtap.split_compound
        parts = sp("유튜브 켜서 어떤 채널 들어가서 최근 영상 틀어줘")
        self.assertGreaterEqual(len(parts), 2)
        self.assertIn("유튜브", parts[0])
        self.assertEqual(sp("볼륨 올려, 스크린샷 찍어줘"), ["볼륨 올려", "스크린샷 찍어줘"])
        self.assertGreaterEqual(len(sp("계산기 켜고 메모장 열어줘")), 2)
        self.assertGreaterEqual(len(sp("메모장 열어줘 그리고 유튜브 켜줘")), 2)
        self.assertEqual(sp("메모장 열어줘"), ["메모장 열어줘"])
        self.assertEqual(sp("유튜브에서 로블록스 검색해줘"), ["유튜브에서 로블록스 검색해줘"])
        self.assertEqual(sp(""), [])

    def test_macro_plan_understands_common_korean_commands(self):
        app = wingtap.WingTapApp.__new__(wingtap.WingTapApp)
        app.stop_event = threading.Event()
        for cmd in ("볼륨 올려", "메모장 열어줘", "계산기 열어줘", "유튜브에서 로블록스 검색해줘", "스크린샷 찍어줘", "창 전환", "지금 몇 시야"):
            plan = app.macro_plan(cmd)
            self.assertIsNotNone(plan, cmd)
            self.assertIn("bubble", plan)
        self.assertIsNone(app.macro_plan("오늘 점심 뭐 먹지"))
        p = app.macro_plan("메모장에 숙제 적어줘")
        self.assertIn("메모장", p["bubble"])


# ---------------------------------------------------------------------------
# 5. 로컬 기억 (~/.wingtap/memory.json)
# ---------------------------------------------------------------------------
class MemoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.orig_path = wingtap.MEMORY_PATH
        wingtap.MEMORY_PATH = Path(self.tmp.name) / "memory.json"

    def tearDown(self):
        wingtap.MEMORY_PATH = self.orig_path
        self.tmp.cleanup()

    def test_remember_and_reuse(self):
        mem = wingtap.load_memory()
        wingtap.remember_success(mem, "유튜브 켜서 영상 틀어줘", "macro")
        wingtap.remember_success(mem, "유튜브 켜서 영상 틀어줘", "macro")
        wingtap.remember_success(mem, "볼륨 올려", "macro")
        wingtap.save_memory(mem)

        loaded = wingtap.load_memory()
        self.assertEqual(len(loaded["successes"]), 2)
        row = [r for r in loaded["successes"] if "유튜브" in r["command"]][0]
        self.assertEqual(row["count"], 2)
        recent = wingtap.recent_successes(loaded, 5)
        self.assertEqual(recent[0]["command"], "볼륨 올려")  # 가장 최근
        hint = wingtap.memory_prompt_hint(loaded)
        self.assertIn("유튜브 켜서 영상 틀어줘", hint)

    def test_aliases(self):
        mem = wingtap.load_memory()
        mem["aliases"]["유튜브"] = "https://www.youtube.com"
        mem["aliases"]["학교"] = "https://school.example"
        wingtap.save_memory(mem)
        loaded = wingtap.load_memory()
        self.assertEqual(wingtap.resolve_alias(loaded, "유튜브"), "https://www.youtube.com")
        self.assertEqual(wingtap.resolve_alias(loaded, "학교 열어줘"), "https://school.example")
        self.assertIsNone(wingtap.resolve_alias(loaded, "메모장"))
        self.assertIn("별칭", wingtap.memory_prompt_hint(loaded))


# ---------------------------------------------------------------------------
# 6. do_action / build_prompt / parse_action_json
# ---------------------------------------------------------------------------
class ActionTest(unittest.TestCase):
    def test_do_action_drag_and_move(self):
        fake = FakePyAutoGUI()
        orig = wingtap.pyautogui
        wingtap.pyautogui = fake
        try:
            app = wingtap.WingTapApp.__new__(wingtap.WingTapApp)
            app.stop_event = threading.Event()
            desc = app.do_action({"action": "drag", "x": 100, "y": 100, "x2": 900, "y2": 900}, 1000, 800)
            self.assertIn("드래그", desc)
            self.assertIn(("moveTo", 100, 80, 0.3), fake.calls)
            self.assertIn(("dragTo", 900, 720, 0.45, "left"), fake.calls)
            desc2 = app.do_action({"action": "move", "x": 500, "y": 500}, 1000, 800)
            self.assertIn("이동", desc2)
            self.assertIn(("moveTo", 500, 400, 0.35), fake.calls)
            desc3 = app.do_action({"action": "click", "x": 500, "y": 500}, 1000, 800)
            self.assertIn("클릭", desc3)
            self.assertIn(("click", 500, 400), fake.calls)
        finally:
            wingtap.pyautogui = orig

    def test_parse_action_json_done_flag(self):
        act = wingtap.parse_action_json('{"done": true, "message": "다 했어요!"}')
        self.assertTrue(act["done"])
        act2 = wingtap.parse_action_json('```json\n{"action": "click", "x": 100, "y": 200, "done": false}\n```')
        self.assertEqual(act2["action"], "click")
        self.assertFalse(act2["done"])

    def test_parse_action_json_with_groq_style_explanations(self):
        # Groq 모델이 앞뒤 설명 + 코드블록으로 감싼 경우
        wrapped = '좋아요, 화면을 분석했어요.\n```json\n{"thought": "로그인 버튼을 누를게요", "action": "click", "x": 312, "y": 480, "message": "로그인 버튼을 누를게요!", "done": false}\n```\n이제 실행하면 됩니다.'
        act = wingtap.parse_action_json(wrapped)
        self.assertEqual(act["action"], "click")
        self.assertEqual(act["x"], 312)
        self.assertIn("로그인", act["message"])
        # 코드블록 표시 없이 설명 속에 JSON 이 섞인 경우 (문자열 안의 중괄호 포함)
        inner_text = '{"a":1}'
        mixed = '결과는 {설명} 그리고 ' + json.dumps(
            {"thought": "click {button} now", "action": "type", "text": inner_text, "done": False},
            ensure_ascii=False,
        ) + ' 끝'
        act2 = wingtap.parse_action_json(mixed)
        self.assertEqual(act2["action"], "type")
        self.assertEqual(act2["text"], inner_text)
        # 펜스 없는 ``` 블록
        act3 = wingtap.parse_action_json('```\n{"done": true, "message": "다 했어요!"}\n```')
        self.assertTrue(act3["done"])
        with self.assertRaises(RuntimeError):
            wingtap.parse_action_json("JSON이 없어요")

    def test_image_data_url_converts_png_to_jpeg(self):
        url = wingtap._image_data_url(tiny_png())
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))

    def test_build_prompt_multistep_fields(self):
        p = wingtap.build_prompt(
            "유튜브 켜서 어떤 채널 들어가서 최근 영상 틀어줘",
            ["1. [유튜브 열기] → 클릭", "2. [채널 클릭] → 클릭"],
            3,
            8,
            1920,
            1080,
            '최근에 성공했던 명령(참고): "볼륨 올려"',
        )
        self.assertIn("원래 목표", p)
        self.assertIn("3 / 8", p)
        self.assertIn("유튜브 켜서 어떤 채널 들어가서 최근 영상 틀어줘", p)
        self.assertIn("지금까지 한 일", p)
        self.assertIn("1. [유튜브 열기]", p)
        self.assertIn('"done": false', p)
        self.assertIn("drag", p)
        self.assertIn("move", p)
        self.assertIn("최근에 성공했던 명령", p)


# ---------------------------------------------------------------------------
# 7. v2.0 — 캐릭터(마스코트)·성향(persona)·저장
# ---------------------------------------------------------------------------
class CharacterTest(unittest.TestCase):
    def test_load_characters_from_assets(self):
        chars = wingtap.load_characters()
        self.assertGreaterEqual(len(chars), 6)
        ids = [c["id"] for c in chars]
        self.assertEqual(ids[0], "cheese")
        for cid in ("cheese", "sol", "dang", "mint", "lav", "ki"):
            self.assertIn(cid, ids)
        for c in chars:
            for field in ("id", "name", "image", "color", "persona", "face"):
                self.assertIn(field, c)
            p = c["persona"]
            self.assertTrue(p["tone"], c["id"])
            for k in ("greeting", "listening", "ack", "thinking", "working", "done", "error"):
                self.assertTrue(p["lines"].get(k), (c["id"], k))
            self.assertTrue(p["bubbles"].get("default"), c["id"])
            img = wingtap.CHARACTERS_DIR / c["image"]
            self.assertTrue(img.exists(), img)
            from PIL import Image as PILImage

            with PILImage.open(img) as im:
                self.assertEqual(im.size, (200, 200), c["id"])

    def test_default_character_is_pink_cheese(self):
        c = wingtap.get_character(None)
        self.assertEqual(c["id"], "cheese")
        self.assertEqual(c["glyph"], "ㅊ")
        self.assertEqual(c["color"].upper(), "#FF8FB8")
        self.assertIn("반말", c["persona"]["style"])

    def test_persona_lines_differ_between_characters(self):
        ch = wingtap.character_map()
        self.assertNotEqual(ch["cheese"]["persona"]["lines"]["ack"], ch["sol"]["persona"]["lines"]["ack"])
        self.assertNotEqual(ch["cheese"]["persona"]["lines"]["done"], ch["dang"]["persona"]["lines"]["done"])
        rng = types.SimpleNamespace(randrange=lambda n: 1 % n)
        self.assertEqual(wingtap.persona_line(ch["cheese"], "done", rng=rng),
                         ch["cheese"]["persona"]["lines"]["done"][1])
        self.assertEqual(wingtap.persona_line(ch["sol"], "greeting"),
                         ch["sol"]["persona"]["lines"]["greeting"][0])
        self.assertEqual(wingtap.persona_bubble(ch["dang"], "click"),
                         ch["dang"]["persona"]["bubbles"]["click"])
        self.assertEqual(wingtap.persona_bubble(ch["dang"], "nope"),
                         ch["dang"]["persona"]["bubbles"]["default"])
        self.assertIn("반말", ch["ki"]["persona"]["style"])
        self.assertIn("존댓말", ch["sol"]["persona"]["style"])

    def test_unknown_character_falls_back_to_default(self):
        self.assertEqual(wingtap.get_character("does-not-exist")["id"], "cheese")
        self.assertEqual(wingtap.normalize_character_id(""), "cheese")

    def test_user_can_add_character_by_data_only(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "characters.json"
            data = json.loads(wingtap.CHARACTERS_JSON.read_text(encoding="utf-8"))
            data["characters"].append({
                "id": "peach", "name": "피치", "glyph": "ㅅ", "color": "#FDBA74", "image": "peach.png",
                "persona": {"tone": "새 친구", "greeting": ["안녕! 나 피치야"], "ack": ["해 볼게!"]},
            })
            p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            chars = wingtap.load_characters(p)
            self.assertIn("peach", [c["id"] for c in chars])
            c = wingtap.get_character("peach", chars)
            self.assertEqual(c["persona"]["lines"]["greeting"][0], "안녕! 나 피치야")
            # 비어 있는 성향 줄은 기본 문구로 채워져 앱이 깨지지 않는다
            self.assertTrue(c["persona"]["lines"]["error"])
            self.assertEqual(c["name"], "피치")

    def test_broken_file_falls_back_without_crashing(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "characters.json"
            p.write_text("{ not json", encoding="utf-8")
            chars = wingtap.load_characters(p)
            self.assertEqual(len(chars), 1)
            self.assertEqual(chars[0]["id"], "cheese")

    def test_character_choice_persisted_in_config(self):
        with tempfile.TemporaryDirectory() as td:
            orig_cfg, orig_dir = wingtap.CONFIG_PATH, wingtap.APP_DIR
            wingtap.APP_DIR = Path(td)
            wingtap.CONFIG_PATH = Path(td) / "config.json"
            try:
                cfg = {"gemini_api_key": "AQ.x"}
                for k, v in wingtap.DEFAULT_CFG.items():
                    cfg.setdefault(k, v)
                wingtap.apply_character_to_config(cfg, "lav")
                wingtap.save_config(cfg)
                loaded = wingtap.load_config()
                self.assertEqual(loaded["character"], "lav")
                self.assertEqual(wingtap.get_character(loaded["character"])["name"], "라브")
                self.assertIn("engine_override", wingtap.DEFAULT_CFG)
                self.assertIn("mascot_visible", wingtap.DEFAULT_CFG)
                self.assertIn("mascot_pos", wingtap.DEFAULT_CFG)
            finally:
                wingtap.CONFIG_PATH, wingtap.APP_DIR = orig_cfg, orig_dir

    def test_builtin_characters_have_vector_strokes_and_faces(self):
        for c in wingtap.load_characters():
            self.assertIn(c["glyph"], wingtap.GLYPH_STROKES)
            self.assertEqual(len(c["face"]["eye_l"]), 2)
            self.assertEqual(len(c["face"]["eye_r"]), 2)
            self.assertEqual(len(c["face"]["mouth"]), 2)
            self.assertGreater(c["face"]["eye_rad"], 0.0)


# ---------------------------------------------------------------------------
# 8. v2.0 — 다정한 한국어 오류 카드 + 로그
# ---------------------------------------------------------------------------
class FriendlyErrorTest(unittest.TestCase):
    def test_each_common_error_maps_to_one_line_korean(self):
        cases = {
            "auth": [
                "API 키가 올바르지 않거나 권한이 없어요. [HTTP 401 API key not valid]",
                "RuntimeError: 403 Forbidden",
                "UNAUTHENTICATED ACCESS_TOKEN_TYPE_UNSUPPORTED",
            ],
            "quota": ["HTTP 429 Too Many Requests", "무료 사용 한도를 잠깐 넘었어요. 1분쯤 뒤에 다시 시도해 주세요."],
            "credit": ["402 Payment Required insufficient credits", "크레딧이 부족해 다음 모델로 다시 시도해요"],
            "model": [
                "모델 'gemini-3.8-flash'을(를) 찾지 못했어요(종료되었을 수 있어요). "
                "⚙ API 키에서 모델을 gemini-3.8-flash로 바꿔 보세요.",
                "404 model_not_found",
            ],
            "network": ["인터넷에 연결하지 못했어요: [Errno -3] Temporary failure"],
            "parse": ["AI 답을 JSON으로 읽지 못했어요: hello"],
            "empty": ["AI가 빈 답을 보냈어요 (finish_reason=stop). 다시 시도해 주세요."],
        }
        for kind, samples in cases.items():
            for sample in samples:
                msg = wingtap.friendly_error(RuntimeError(sample))
                self.assertEqual(msg, wingtap.FRIENDLY_MESSAGES[kind], (kind, sample, msg))
                self.assertNotIn("\n", msg)
                for raw in ("HTTP", "RuntimeError", "not valid", "Too Many"):
                    self.assertNotIn(raw, msg)

    def test_direct_keys_and_default(self):
        for key in ("no_key", "failsafe", "max_steps", "unknown", "mic", "mic_fail"):
            self.assertEqual(wingtap.friendly_error(key), wingtap.FRIENDLY_MESSAGES[key])
        self.assertEqual(wingtap.friendly_error(ValueError("완전히 알 수 없는 것")),
                         wingtap.FRIENDLY_MESSAGES["default"])

    def test_log_records_original_cause_only_in_file(self):
        with tempfile.TemporaryDirectory() as td:
            orig = wingtap.LOG_PATH
            wingtap.LOG_PATH = Path(td) / "wingtap.log"
            try:
                try:
                    raise RuntimeError("HTTP 401 API key not valid: details-xyz")
                except RuntimeError as e:
                    self.assertNotIn("details-xyz", wingtap.friendly_error(e))
                    wingtap.log_exception("unit", e)
                txt = wingtap.LOG_PATH.read_text(encoding="utf-8")
                self.assertIn("[error]", txt)
                self.assertIn("details-xyz", txt)
                self.assertIn("Traceback", txt)
                wingtap.log_event("unit", "plain message")
                self.assertIn("plain message", wingtap.LOG_PATH.read_text(encoding="utf-8"))
            finally:
                wingtap.LOG_PATH = orig


# ---------------------------------------------------------------------------
# 9. v2.0 — 연결 방식 직접 선택(엔진 override)
# ---------------------------------------------------------------------------
class EngineOverrideTest(unittest.TestCase):
    def test_auto_and_manual_override(self):
        self.assertEqual(wingtap.engine_for_key("gsk_abc", "auto"), "Groq")
        self.assertEqual(wingtap.engine_for_key("AIzaSyAbc", "auto"), "Gemini")
        self.assertEqual(wingtap.engine_for_key("AIzaSyAbc", "OpenRouter"), "OpenRouter")
        self.assertEqual(wingtap.engine_for_key("gsk_abc", "Gemini"), "Gemini")
        self.assertEqual(wingtap.engine_for_key("sk-or-v1-x", "bogus"), "OpenRouter")
        self.assertEqual(wingtap.engine_for_key("sk-proj-abc", "auto"), "OpenAI")

    def test_manual_engine_routes_request_even_if_prefix_differs(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            return FakeHTTPResponse({"choices": [{"message": {"content": "ok"}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("AIzaSy-looking-key", "gemini-3.8-flash", "hi", b"png", engine="Groq")
        finally:
            wingtap.urllib.request.urlopen = orig
        self.assertEqual(out, "ok")
        self.assertEqual(captured["url"], wingtap.GROQ_API_URL)
        self.assertEqual(captured["headers"].get("authorization"), "Bearer AIzaSy-looking-key")

    def test_manual_gemini_routes_gsk_key_to_gemini(self):
        captured = {}

        def fake_urlopen(req, timeout=0):
            captured["url"] = req.full_url
            captured["headers"] = {k.lower(): v for k, v in dict(req.headers).items()}
            return FakeHTTPResponse({"candidates": [{"content": {"parts": [{"text": "ok"}]}}]})

        orig = wingtap.urllib.request.urlopen
        wingtap.urllib.request.urlopen = fake_urlopen
        try:
            out = wingtap.ask_ai("gsk_something", "gemini-3.8-flash", "hi", engine="Gemini")
        finally:
            wingtap.urllib.request.urlopen = orig
        self.assertEqual(out, "ok")
        self.assertIn("generativelanguage.googleapis.com", captured["url"])
        self.assertEqual(captured["headers"].get("x-goog-api-key"), "gsk_something")


# ---------------------------------------------------------------------------
# 10. v2.0 — 오버레이 카드/색 도우미
# ---------------------------------------------------------------------------
class OverlayCardStyleTest(unittest.TestCase):
    def test_show_card_is_compact_dark_glass_not_red(self):
        ov, _clock = make_overlay()
        ov.show_card("키가 만료됐거나 잘못됐어요 — 설정에서 다시 넣어 주세요", wingtap.DANGER)
        polys = [it for it in ov.canvas.items.values() if it["kind"] == "polygon"]
        self.assertTrue(polys)
        fills = [it["kw"].get("fill") for it in polys]
        self.assertIn(wingtap.GLASS, fills)
        self.assertNotIn("#ef4444", fills)
        self.assertNotIn(wingtap.DANGER, [it["kw"].get("outline") for it in polys])
        self.assertIn(wingtap.SOFT_ROSE, [it["kw"].get("outline") for it in polys])
        texts = [it["kw"].get("text") for it in ov.canvas.items.values() if it["kind"] == "text"]
        self.assertTrue(any("설정에서 다시" in (t or "") for t in texts))
        self.assertFalse(any("\n" in (t or "") for t in texts if "설정에서 다시" in (t or "")))

    def test_soft_accent_and_mix_color(self):
        self.assertEqual(wingtap.soft_accent("#ef4444"), wingtap.SOFT_ROSE)
        self.assertEqual(wingtap.soft_accent("#f59e0b"), wingtap.SOFT_AMBER)
        self.assertEqual(wingtap.soft_accent("#22c55e"), wingtap.SOFT_GREEN)
        self.assertEqual(wingtap.mix_color("#000000", "#ffffff", 0.5), "#808080")
        self.assertTrue(wingtap.mix_color("bad", "#ffffff", 0.5).startswith("#"))
        pts = wingtap.rr_points(0, 0, 100, 40, 12)
        self.assertEqual(len(pts), 24)


if __name__ == "__main__":
    unittest.main(verbosity=2)
