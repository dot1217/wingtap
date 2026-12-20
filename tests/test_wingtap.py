#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""WingTap (PC용) 단위 테스트 — Tk/네트워크 없이 돌아가도록 가짜 캔버스·시계·pyautogui를 쓴다."""
import json
import sys
import tempfile
import threading
import types
import unittest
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
            out = wingtap.ask_gemini("  AQ.test-key-123  ", "gemini-2.5-flash", "hello", b"pngbytes")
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
