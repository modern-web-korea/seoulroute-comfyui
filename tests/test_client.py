"""가짜 서버로 클라이언트 규칙을 시험합니다. ComfyUI 없이 돌아갑니다.

실행: python -m unittest discover -s tests
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from seoulroute_nodes import client as client_mod  # noqa: E402
from seoulroute_nodes.client import SeoulRouteClient  # noqa: E402
from seoulroute_nodes.config import Config, key_mode, load_config, parse_api_origin  # noqa: E402
from seoulroute_nodes.errors import SeoulRouteError  # noqa: E402
from seoulroute_nodes.request import build_body, validate  # noqa: E402

EVENT_KEY = "A" * 43
GENERAL_KEY = "sr_" + "a" * 16 + "_" + "B" * 43
JOB = "vj_00000000-0000-4000-8000-000000000001"
ASSET = "00000000-0000-4000-8000-0000000000aa"
MP4 = b"\x00\x00\x00\x18ftypmp42" + b"x" * 1000


async def _fast_sleep(seconds, interrupted):
    if interrupted():
        raise SeoulRouteError("interrupted")
    await asyncio.sleep(0)


class FakeServer:
    def __init__(self):
        self.create_replies: list[tuple[int, dict | None]] = []
        self.statuses = ["queued", "running", "succeeded"]
        self.requests: list[dict] = []
        self.app = web.Application()
        self.app.router.add_post("/v1/video/generations", self.create)
        self.app.router.add_get("/v1/video/generations/{id}", self.status)
        self.app.router.add_get("/v1/video/generations/{id}/content/{asset}", self.content)
        self.app.router.add_get("/v1/video/models", self.models)
        self.app.router.add_get("/v1/event/usage", self.usage)

    async def create(self, request):
        self.requests.append({"headers": request.headers.copy(), "body": await request.text()})
        status, body = self.create_replies.pop(0) if self.create_replies else (202, None)
        if status == 302:
            return web.Response(status=302, headers={"location": "https://evil.example/"})
        if status == 202 and body is None:
            body = {"id": JOB, "task_id": JOB, "status": "queued", "model": "happyhorse-1.1-t2v"}
        return web.json_response(body, status=status)

    async def status(self, request):
        state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        results = [{"id": ASSET, "url": f"/v1/video/generations/{JOB}/content/{ASSET}"}] if state == "succeeded" else []
        return web.json_response({"task": {"id": request.match_info["id"], "status": state, "model": "m",
                                           "content": None, "results": results, "usage": None, "error": None}})

    async def content(self, request):
        return web.Response(body=MP4, content_type="video/mp4")

    async def models(self, request):
        return web.json_response({"object": "list", "data": [
            {"id": "happyhorse-1.1-i2v", "kind": "video", "format": "happyhorse", "duration": {"min": 3, "max": 15},
             "resolutions": ["720P", "1080P"], "ratios": None,
             "image_input": {"mode": "first_frame", "min": 1, "max": 1, "max_bytes": 20971520,
                             "mime_types": ["image/png"]}, "defaults": None}]})

    async def usage(self, request):
        return web.json_response({"limit": "10000", "usage_remaining": "9000"})


class ClientTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self._sleep = client_mod.interruptible_sleep
        client_mod.interruptible_sleep = _fast_sleep
        self.server = FakeServer()
        self.runner = web.AppRunner(self.server.app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.config = Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                             max_image_bytes=10 * 1024 * 1024)
        self.session = aiohttp.ClientSession()
        self.client = SeoulRouteClient(self.config, self.session)
        self.body = build_body("happyhorse-1.1-t2v", "a cat", duration=5, resolution="720P", ratio="16:9",
                               seed=1, first_frame=None, references=[])

    async def asyncTearDown(self):
        client_mod.interruptible_sleep = self._sleep
        await self.session.close()
        await self.runner.cleanup()

    async def test_create_retries_with_same_key_and_body(self):
        self.server.create_replies = [(500, {"error": {"code": "server_error", "message": "x"}}), (202, None)]
        accepted = await self.client.create(self.body, "comfyui:k1")
        self.assertEqual(accepted["id"], JOB)
        self.assertEqual(len(self.server.requests), 2)
        keys = {r["headers"].get("Idempotency-Key") for r in self.server.requests}
        bodies = {r["body"] for r in self.server.requests}
        self.assertEqual(keys, {"comfyui:k1"})
        self.assertEqual(len(bodies), 1)
        self.assertEqual(self.server.requests[0]["headers"]["Authorization"], f"Bearer {EVENT_KEY}")

    async def test_create_limit_is_not_retried(self):
        self.server.create_replies = [(402, {"error": {"code": "event_budget_exceeded", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k2")
        self.assertEqual(ctx.exception.code, "limit_exceeded")
        self.assertEqual(len(self.server.requests), 1)

    async def test_upstream_rejection_is_not_retried(self):
        self.server.create_replies = [(502, {"error": {"code": "media_upstream_rejected", "message": "x"},
                                             "seoulroute": {"rejection": "content_policy", "field": "prompt",
                                                            "next_action": "change_prompt"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k3")
        self.assertEqual(ctx.exception.code, "media_upstream_rejected")
        self.assertIn("content_policy", str(ctx.exception))
        self.assertEqual(len(self.server.requests), 1)

    async def test_intake_paused_is_not_retried(self):
        self.server.create_replies = [(503, {"error": {"code": "media_intake_paused", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k4")
        self.assertEqual(ctx.exception.code, "media_intake_paused")
        self.assertEqual(len(self.server.requests), 1)

    async def test_repeated_5xx_becomes_uncertain(self):
        self.server.create_replies = [(503, {"error": {"code": "media_unavailable", "message": "x"}})] * 4
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k5")
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.assertIn("comfyui:k5", str(ctx.exception))
        self.assertEqual(len(self.server.requests), 4)

    async def test_redirect_is_refused(self):
        self.server.create_replies = [(302, None)]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k6")
        self.assertEqual(ctx.exception.code, "redirect_refused")

    async def test_wait_and_download(self):
        task = await self.client.wait(JOB, timeout=60)
        self.assertEqual(task["status"], "succeeded")
        data = await self.client.download(JOB, task["results"][0]["id"])
        self.assertEqual(data, MP4)

    async def test_wait_timeout_keeps_job_id(self):
        self.server.statuses = ["running"]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=0)
        self.assertEqual(ctx.exception.code, "wait_timeout")
        self.assertIn(JOB, str(ctx.exception))

    async def test_interrupt_stops_waiting(self):
        self.server.statuses = ["running"]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=600, interrupted=lambda: True)
        self.assertEqual(ctx.exception.code, "interrupted")

    async def test_models_and_usage(self):
        models = await self.client.video_models()
        self.assertEqual(models[0]["id"], "happyhorse-1.1-i2v")
        usage = await self.client.event_usage()
        self.assertEqual(usage["usage_remaining"], "9000")

    async def test_errors_never_contain_key(self):
        self.server.create_replies = [(401, {"error": {"code": "unauthenticated", "message": EVENT_KEY}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:k7")
        self.assertNotIn(EVENT_KEY, str(ctx.exception))
        self.assertNotIn(EVENT_KEY, repr(self.config))


class ConfigTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["SEOULROUTE_CONFIG_DIR"] = self.tmp.name

    def tearDown(self):
        os.environ.pop("SEOULROUTE_CONFIG_DIR", None)
        self.tmp.cleanup()

    def test_key_mode(self):
        self.assertEqual(key_mode(EVENT_KEY), "event")
        self.assertEqual(key_mode(GENERAL_KEY), "general")
        self.assertIsNone(key_mode("sk-123"))

    def test_origin(self):
        self.assertEqual(parse_api_origin("https://api.example.com/"), "https://api.example.com")
        self.assertIsNone(parse_api_origin("http://api.example.com"))
        self.assertEqual(parse_api_origin("http://127.0.0.1:8787"), "http://127.0.0.1:8787")
        self.assertIsNone(parse_api_origin("https://api.example.com/v1"))

    def test_event_key_defaults_to_gateway(self):
        cfg = load_config({"SEOULROUTE_API_KEY": EVENT_KEY})
        self.assertEqual(cfg.api_origin, "https://gateway.seoulroute.ai")

    def test_general_key_needs_url(self):
        with self.assertRaises(SeoulRouteError) as ctx:
            load_config({"SEOULROUTE_API_KEY": GENERAL_KEY})
        self.assertEqual(ctx.exception.code, "config_api_url_missing")

    def test_file_config(self):
        Path(self.tmp.name, "config.json").write_text(json.dumps(
            {"api_key": GENERAL_KEY, "api_url": "https://stg.example.com", "models": ["wan-x", "bad model"]}))
        cfg = load_config({})
        self.assertEqual(cfg.mode, "general")
        self.assertEqual(cfg.extra_models, ("wan-x",))

    def test_env_overrides_file(self):
        Path(self.tmp.name, "config.json").write_text(json.dumps({"api_key": GENERAL_KEY}))
        cfg = load_config({"SEOULROUTE_API_KEY": EVENT_KEY})
        self.assertEqual(cfg.mode, "event")


class RequestTest(unittest.TestCase):
    def test_body_shape(self):
        body = build_body("happyhorse-1.1-i2v", " hi ", duration=5, resolution="720P", ratio=None, seed=3,
                          first_frame="data:image/png;base64,AA", references=[])
        self.assertEqual(body["prompt"], "hi")
        self.assertEqual(body["metadata"]["input"]["media"], [{"type": "first_frame", "url": "data:image/png;base64,AA"}])
        self.assertNotIn("ratio", body["metadata"]["parameters"])

    def test_prompt_required(self):
        with self.assertRaises(SeoulRouteError):
            build_body("m", "  ", duration=5, resolution="720P", ratio=None, seed=None, first_frame=None, references=[])

    def test_model_mismatch_without_catalog(self):
        with self.assertRaises(SeoulRouteError) as ctx:
            validate("happyhorse-1.1-i2v", duration=5, resolution="720P", ratio=None, first_frame=0, references=0,
                     image_bytes=[], capability=None)
        self.assertEqual(ctx.exception.code, "model_mismatch")

    def test_catalog_duration(self):
        cap = {"duration": {"min": 3, "max": 15}, "resolutions": ["720P"], "ratios": None,
               "image_input": {"mode": "first_frame", "min": 1, "max": 1, "max_bytes": 100}}
        with self.assertRaises(SeoulRouteError):
            validate("x", duration=20, resolution="720P", ratio=None, first_frame=1, references=0,
                     image_bytes=[10], capability=cap)
        validate("x", duration=5, resolution="720P", ratio=None, first_frame=1, references=0,
                 image_bytes=[10], capability=cap)


class ImageTest(unittest.TestCase):
    def test_png_data_uri(self):
        import numpy as np

        from seoulroute_nodes.images import encode_png, tensor_to_pils, to_data_uri

        arr = np.random.rand(2, 64, 48, 3).astype("float32")
        pils = tensor_to_pils(arr)
        self.assertEqual(len(pils), 2)
        png = encode_png(pils[0], 10 * 1024 * 1024)
        self.assertTrue(png.startswith(b"\x89PNG"))
        self.assertTrue(to_data_uri(png).startswith("data:image/png;base64,"))


if __name__ == "__main__":
    unittest.main()
