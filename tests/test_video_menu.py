import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from seoulroute_nodes.config import video_menu_settings  # noqa: E402
from seoulroute_nodes.errors import SeoulRouteError  # noqa: E402
from seoulroute_nodes.request import build_body, check_public_selection, video_menu  # noqa: E402

GENERAL = "sr_" + "a" * 16 + "_" + "B" * 43
PUBLIC = "https://API.SeoulRoute.ai:443/"
TEXT = "happyhorse-1.1-t2v"
IMAGE = "happyhorse-1.1-i2v"


class VideoMenuTests(unittest.TestCase):
    def menu(self, file_config, **env):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "config.json").write_text(json.dumps(file_config), encoding="utf-8")
            with patch.dict(os.environ, {"SEOULROUTE_CONFIG_DIR": tmp, **env}, clear=True):
                return video_menu(*video_menu_settings())

    def test_public_console_and_setup_defaults(self):
        for key in (GENERAL, GENERAL.replace("sr_", "kh_"), ""):
            self.assertEqual(self.menu({"api_key": key, "api_url": PUBLIC}),
                             ([TEXT], ["720P", "1080P"]))

    def test_event_and_custom_server_keep_alternate_options(self):
        for cfg in ({"api_key": "Z" * 43},
                    {"api_key": GENERAL, "api_url": "https://example.org"}):
            self.assertEqual(self.menu(cfg), ([TEXT, IMAGE, "wan3.0-video"], ["480P", "720P", "1080P"]))

    def test_environment_overrides_file_without_exposing_key(self):
        cfg = {"api_key": "Z" * 43, "models": [TEXT, "custom", "custom"]}
        self.assertEqual(self.menu(cfg, SEOULROUTE_API_KEY=GENERAL, SEOULROUTE_API_URL=PUBLIC),
                         ([TEXT, "custom"], ["720P", "1080P"]))

    def test_old_workflows_do_not_silently_change_paid_inputs(self):
        for model, resolution in ((TEXT, "480P"), (IMAGE, "720P"), ("wan3.0-video", "720P")):
            with self.assertRaises(SeoulRouteError) as caught:
                check_public_selection(model, resolution, ())
            self.assertEqual(caught.exception.code, "video_not_listed")
        check_public_selection(TEXT, "1080P", ())
        check_public_selection("custom", "720P", ("custom",))

    def test_examples_identify_required_access(self):
        for kind, model in (("text", TEXT), ("image", IMAGE)):
            path = ROOT / "example_workflows" / f"SeoulRoute_{kind}_to_video.json"
            graph = json.loads(path.read_text(encoding="utf-8"))
            node = next(n for n in graph["nodes"] if n["type"] == "SeoulRoute_VideoGenerate")
            self.assertEqual(node["widgets_values"][0], model)
            self.assertEqual(node["widgets_values"][2:4], [3, "720P"])
            if kind == "image":
                self.assertIn("requires i2v access", node["title"])

    def test_watermark_is_sent_only_when_requested(self):
        make = lambda **kw: build_body(TEXT, "p", duration=3, resolution="720P", ratio="16:9", seed=0,
                                       first_frame=None, references=[], **kw)
        # 끈 상태의 본문은 이전 판과 같아야 이미 접수한 작업을 찾을 수 있습니다
        self.assertNotIn("watermark", json.dumps(make()))
        self.assertEqual(make(), make(watermark=False))
        self.assertIs(make(watermark=True)["metadata"]["parameters"]["watermark"], True)

    def test_uncertain_end_extends_resend_window(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            rows = [{"t": 1000, "event": "sent"}, {"t": 1600, "event": "uncertain"}]
            Path(tmp, "jobs.jsonl").write_text("".join(
                json.dumps({**r, "idempotency_key": "k", "body_hash": "h"}) + "\n" for r in rows), encoding="utf-8")
            self.assertEqual(jobs.find_open(Path(tmp), "h", now=1300 + jobs.RESUME_WINDOW)["idempotency_key"], "k")
            self.assertIsNone(jobs.find_open(Path(tmp), "h", now=1601 + jobs.RESUME_WINDOW))
