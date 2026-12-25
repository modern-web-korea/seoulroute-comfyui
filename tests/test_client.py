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
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock, patch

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
        self.before_reply = None
        self.job_replies = []
        self.download_errors = []
        self.download_headers = {}
        self.downloads = []
        self.catalog_reply = None
        self.catalog_queries = 0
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
        if self.before_reply:
            await self.before_reply(status)
        if status == 302:
            return web.Response(status=302, headers={"location": "https://evil.example/"})
        if status == 202 and body is None:
            body = {"id": JOB, "task_id": JOB, "status": "queued", "model": "happyhorse-1.1-t2v"}
        return web.json_response(body, status=status)

    async def status(self, request):
        if self.job_replies:
            status, body = self.job_replies.pop(0)
            return web.json_response(body, status=status)
        state = self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]
        results = [{"id": ASSET, "url": f"/v1/video/generations/{JOB}/content/{ASSET}"}] if state == "succeeded" else []
        return web.json_response({"task": {"id": request.match_info["id"], "status": state, "model": "m",
                                           "content": None, "results": results, "usage": None, "error": None}})

    async def content(self, request):
        self.downloads.append(request.path)
        if self.download_errors:
            status, code = self.download_errors.pop(0)
            return web.json_response({"error": {"code": code}}, status=status, headers=self.download_headers)
        return web.Response(body=MP4, content_type="video/mp4")

    async def models(self, request):
        self.catalog_queries += 1
        if self.catalog_reply:
            status, body = self.catalog_reply
            return web.json_response(body, status=status)
        return web.json_response({"object": "list", "data": [
            {"id": "happyhorse-1.1-i2v", "kind": "video", "format": "happyhorse", "duration": {"min": 3, "max": 15},
             "resolutions": ["720P", "1080P"], "ratios": None,
             "image_input": {"mode": "first_frame", "min": 1, "max": 1, "max_bytes": 20971520,
                             "mime_types": ["image/png"]}, "defaults": None}]})

    async def usage(self, request):
        return web.json_response({"limit": "10000", "usage_remaining": "9000"})


class ServerCase(unittest.IsolatedAsyncioTestCase):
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

class ClientTest(ServerCase):
    async def test_general_model_list_errors_are_not_video_errors(self):
        for status, code in [(403, "forbidden"), (404, "not_found")]:
            with self.subTest(status=status):
                self.client._json = AsyncMock(return_value=(status, {"error": {"code": code}}, None))
                with self.assertRaises(SeoulRouteError) as ctx:
                    await self.client.general_models()
                self.assertEqual(ctx.exception.code, "general_models_unavailable")
                self.assertIn("일반 모델", str(ctx.exception))
                self.assertIn("general model", str(ctx.exception))

    def test_result_host_failure_points_to_fetch(self):
        err = client_mod.map_error(503, {"error": {"code": "media_unavailable", "message": EVENT_KEY}},
                                   scope="download", job_id=JOB)
        self.assertIn("Fetch", str(err))
        self.assertIn(JOB, str(err))
        self.assertNotIn(EVENT_KEY, str(err))

    async def test_general_models_checks_credentials_and_filters_ids(self):
        from unittest.mock import AsyncMock
        self.client._json = AsyncMock(return_value=(401, {"error": {"code": "invalid_api_key"}}, None))
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.general_models()
        self.assertEqual(ctx.exception.code, "unauthenticated")
        self.client._json.assert_awaited_once_with("GET", "/v1/models", client_mod.TIMEOUT_REQUEST)
        self.client._json.return_value = (200, {"data": [{"id": "m"}, None, {"id": EVENT_KEY}, {"id": "<html>"}]}, None)
        self.assertEqual(await self.client.general_models(), ["m"])

    async def test_no_retry_on_queue_full_or_mismatch(self):
        for status, code, reason, mapped in [
            (429, "media_queue_full", None, "media_queue_full"),
            (409, "idempotency_conflict", "request_mismatch", "request_mismatch"),
            (409, "idempotency_conflict", "retry_limit", "retry_limit"),
            (409, "idempotency_retry_limit", None, "retry_limit"),
            (402, "insufficient_balance", None, "insufficient_balance"),
            (402, "event_limit_exceeded", None, "event_limit_exceeded"),
            (403, "model_not_allowed", None, "model_not_allowed"),
        ]:
            with self.subTest(code=code, reason=reason):
                self.server.requests.clear()
                self.server.create_replies = [(status, {"error": {"code": code, "reason": reason}})]
                with self.assertRaises(SeoulRouteError) as ctx:
                    await self.client.create(self.body, "comfyui:queue")
                self.assertEqual(ctx.exception.code, mapped)
                self.assertEqual(len(self.server.requests), 1)

    async def test_event_in_progress_states_and_replayed(self):
        from seoulroute_nodes.flow import Hooks, generate
        self.server.create_replies = [(202, {"id": JOB, "replayed": True})]
        self.server.statuses = ["submitting", "reconciling", "succeeded"]
        with tempfile.TemporaryDirectory() as tmp:
            res = await generate(self.client, self.body, log_dir=Path(tmp), timeout=2,
                                 dest=Path(tmp) / "test.mp4", hooks=Hooks())
            self.assertTrue(res.resumed)
            self.assertEqual(len(self.server.requests), 1)

    async def test_expired_or_uncertain_job_does_not_submit_again(self):
        from unittest.mock import AsyncMock
        from seoulroute_nodes.flow import Hooks, generate
        for code, expected in [("result_expired", "result_expired"), ("storage_failed", "storage_failed"),
                               ("outcome_unknown", "job_outcome_unknown"), ("unknown", "job_outcome_unknown"),
                               (None, "job_outcome_unknown")]:
            with self.subTest(code=code), tempfile.TemporaryDirectory() as tmp:
                self.server.requests.clear()
                self.client.wait = AsyncMock(return_value={"status": "failed", "error_code": code})
                for _ in range(2):
                    with self.assertRaises(SeoulRouteError) as ctx:
                        await generate(self.client, self.body, log_dir=Path(tmp), timeout=2,
                                       dest=Path(tmp) / "test.mp4", hooks=Hooks())
                    self.assertEqual(ctx.exception.code, expected)
                    self.assertIn("seed", str(ctx.exception))
                self.assertEqual(len(self.server.requests), 1)

    def test_provisional_and_unavailable_usage(self):
        from seoulroute_nodes.display import describe_usage
        lines = describe_usage({"usage": {"state": "provisional", "amount": "12.25"},
                                "usage_remaining": None, "has_unsettled_usage": True})
        self.assertIn("12.25 KRW (잠정 / provisional)", lines[1])
        self.assertIn("unknown", lines[2])
        self.assertIn("unsettled", lines[3])
        lines = describe_usage({"usage": {"state": "unavailable", "amount": "0"}})
        self.assertNotIn("0 KRW", "\n".join(lines))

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
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "out.mp4"
            size = await self.client.download(JOB, task["results"][0]["id"], dest)
            self.assertEqual(size, len(MP4))
            self.assertEqual(dest.read_bytes(), MP4)
            self.assertFalse((Path(tmp) / "out.mp4.part").exists())

    async def test_wait_timeout_keeps_job_id(self):
        self.server.statuses = ["running"]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=0)
        self.assertEqual(ctx.exception.code, "wait_timeout")
        self.assertIn(JOB, str(ctx.exception))

    async def test_interrupt_stops_waiting_and_keeps_job_id(self):
        self.server.statuses = ["running"]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=600, interrupted=lambda: True)
        self.assertEqual(ctx.exception.code, "interrupted")
        self.assertEqual(ctx.exception.job_id, JOB)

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

    def test_broken_file_does_not_block_env_key(self):
        Path(self.tmp.name, "config.json").write_text("{broken")
        self.assertEqual(load_config({"SEOULROUTE_API_KEY": EVENT_KEY}).mode, "event")
        with self.assertRaises(SeoulRouteError) as ctx:
            load_config({})
        self.assertEqual(ctx.exception.code, "config_file_invalid")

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



class ReviewRegressionTest(ServerCase):
    """교차 검증(2026-11-26) 지적의 회귀 시험입니다."""

    async def test_split_json_body_is_read_to_end(self):
        # 거절 응답이 여러 조각으로 와도 media_upstream_rejected를 읽고 다시 보내지 않아야 합니다
        async def chunked(request):
            self.server.requests.append({"headers": request.headers.copy(), "body": await request.text()})
            resp = web.StreamResponse(status=502, headers={"content-type": "application/json"})
            await resp.prepare(request)
            payload = json.dumps({"error": {"code": "media_upstream_rejected", "message": "x"}}).encode()
            await resp.write(payload[:10])
            await asyncio.sleep(0.05)
            await resp.write(payload[10:])
            await resp.write_eof()
            return resp
        app = web.Application()
        app.router.add_post("/v1/video/generations", chunked)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        try:
            with self.assertRaises(SeoulRouteError) as ctx:
                await client.create(self.body, "comfyui:split")
            self.assertEqual(ctx.exception.code, "media_upstream_rejected")
            self.assertEqual(len(self.server.requests), 1)
        finally:
            await runner.cleanup()

    async def test_interrupt_before_first_post_sends_nothing(self):
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:i0", interrupted=lambda: True)
        self.assertEqual(ctx.exception.code, "interrupted")
        self.assertEqual(len(self.server.requests), 0)

    async def test_interrupt_after_uncertain_reports_uncertain(self):
        self.server.create_replies = [(500, None)]
        calls = {"n": 0}

        def interrupted():
            calls["n"] += 1
            return calls["n"] > 1  # 첫 POST 전에는 아니고, 재시도 대기 중에 중단
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:i1", interrupted=interrupted)
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.assertIn("comfyui:i1", str(ctx.exception))

    async def test_repeated_409_is_uncertain(self):
        self.server.create_replies = [(409, {"error": {"code": "idempotency_conflict", "message": "x"}})] * 4
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:c1")
        self.assertEqual(ctx.exception.code, "create_uncertain")

    async def test_503_kind_unavailable_retries_same_key(self):
        self.server.create_replies = [(503, {"error": {"code": "media_kind_unavailable", "message": "x"}}), (202, None)]
        accepted = await self.client.create(self.body, "comfyui:k503")
        self.assertEqual(accepted["id"], JOB)
        self.assertEqual({r["headers"].get("idempotency-key") for r in self.server.requests}, {"comfyui:k503"})

    async def test_rejection_notice_is_filtered(self):
        self.server.create_replies = [(502, {"error": {"code": "media_upstream_rejected", "message": "x"},
                                             "seoulroute": {"rejection": EVENT_KEY, "field": "a b " + EVENT_KEY,
                                                            "next_action": "check_settings"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:r1")
        self.assertNotIn(EVENT_KEY, str(ctx.exception))
        self.assertIn("check_settings", str(ctx.exception))

    async def test_unknown_status_and_error_code_are_not_shown(self):
        async def weird(request):
            if request.query.get("v") == "1":
                return web.json_response({"task": {"id": JOB, "status": ["x"], "results": {}}})
            return web.json_response({"task": {"id": JOB, "status": "succeeded", "results": {"a": 1},
                                               "error": {"code": EVENT_KEY}}})
        app = web.Application()
        app.router.add_get("/v1/video/generations/{id}", weird)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        try:
            task = await client.get(JOB)
            self.assertEqual(task["error_code"], "unknown")
            self.assertEqual(task["asset_ids"], [])
            client._url = lambda path: f"http://127.0.0.1:{port}{path}?v=1"
            with self.assertRaises(SeoulRouteError) as ctx:
                await client.get(JOB)
            self.assertEqual(ctx.exception.code, "unexpected_response")
            self.assertEqual(ctx.exception.job_id, JOB)
        finally:
            await runner.cleanup()

    async def test_wait_respects_deadline(self):
        import time as _t
        client_mod.interruptible_sleep = self._sleep  # 실제 대기로 시험합니다

        async def slow_get(job_id, *, timeout):
            await asyncio.sleep(0.3)
            return {"status": "running"}
        self.client.get = slow_get
        started = _t.monotonic()
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=1.0)
        self.assertEqual(ctx.exception.code, "wait_timeout")
        self.assertLess(_t.monotonic() - started, 2.5)

    async def test_download_rejects_non_video(self):
        async def html(request):
            return web.Response(text="<html>oops</html>", content_type="text/html")
        app = web.Application()
        app.router.add_get("/v1/video/generations/{id}/content/{a}", html)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(SeoulRouteError) as ctx:
                    await client.download(JOB, ASSET, Path(tmp) / "x.mp4")
                self.assertEqual(ctx.exception.code, "unexpected_response")
                self.assertEqual(ctx.exception.job_id, JOB)
                self.assertFalse((Path(tmp) / "x.mp4").exists())
        finally:
            await runner.cleanup()


class FlowTest(ServerCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()
        await super().asyncTearDown()

    async def _run(self, **kw):
        from seoulroute_nodes.flow import Hooks, generate
        return await generate(self.client, self.body, log_dir=self.log, timeout=60,
                              dest=self.log / "out.mp4", hooks=Hooks(**kw))

    def _events(self):
        from seoulroute_nodes import jobs
        return [json.loads(line)["event"] for line in (self.log / jobs.LOG_NAME).read_text().splitlines()]

    @asynccontextmanager
    async def _rejected_with_pending(self, status=429, code="media_queue_full", replies=None):
        """첫 거절이 기록될 때까지 두 번째 응답을 보류합니다. 세 번째 요청부터는 바로 답합니다."""
        self.client = SeoulRouteClient(replace(self.config, api_key=GENERAL_KEY, mode="general"), self.session)
        self.server.requests.clear()
        self.server.create_replies = [(status, {"error": {"code": code}}), *(replies or [(202, None)])]
        first, second, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

        async def before_reply(_status):
            if len(self.server.requests) == 1:
                first.set()
                await asyncio.wait_for(second.wait(), 5)
            elif len(self.server.requests) == 2:
                second.set()
                await asyncio.wait_for(release.wait(), 5)

        self.server.before_reply = before_reply
        one = asyncio.create_task(self._run())
        await asyncio.wait_for(first.wait(), 5)
        two = asyncio.create_task(self._run())
        try:
            with self.assertRaises(SeoulRouteError) as ctx:
                await one
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(self._events(), ["reserved", "sent", "reserved", "sent", "rejected"])
            yield two, release
        finally:
            release.set()
            self.server.before_reply = None
            await asyncio.gather(two, return_exceptions=True)

    async def test_pending_submit_cancelled_after_other_rejection(self):
        async with self._rejected_with_pending() as (pending, _):
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
        self.assertEqual(self._events(), ["reserved", "sent", "reserved", "sent", "rejected"])
        again = await self._run()
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(len({r["headers"]["idempotency-key"] for r in self.server.requests}), 1)
        self.assertTrue(again.resumed)

    async def test_pending_submit_uncertain_after_other_rejection(self):
        async with self._rejected_with_pending(replies=[(500, None)] * 4) as (pending, release):
            release.set()
            with self.assertRaises(SeoulRouteError) as ctx:
                await pending
            self.assertEqual(ctx.exception.code, "create_uncertain")
        self.assertEqual(len(self.server.requests), 5)
        self.assertEqual(self._events(), ["reserved", "sent", "reserved", "sent", "rejected", "uncertain"])
        again = await self._run()
        self.assertEqual(len({r["headers"]["idempotency-key"] for r in self.server.requests}), 1)
        self.assertTrue(again.resumed)

    async def test_pending_submit_third_run_before_acceptance(self):
        async with self._rejected_with_pending() as (pending, release):
            third = await self._run()
            self.assertFalse(pending.done())
            release.set()
            self.assertEqual((await pending).job_id, third.job_id)
        self.assertEqual(len(self.server.requests), 3)
        self.assertEqual(len({r["headers"]["idempotency-key"] for r in self.server.requests}), 1)
        self.assertTrue(third.resumed)

    async def test_pending_submit_exhausted_key_after_uncertain_run(self):
        self.server.create_replies = [(503, None)] * 4 + [(502, {"error": {"code": "media_upstream_rejected"}})]
        for code in ("create_uncertain", "media_upstream_rejected"):
            with self.assertRaises(SeoulRouteError) as ctx:
                await self._run()
            self.assertEqual(ctx.exception.code, code)
        self.assertEqual(self._events(), ["reserved", "sent", "uncertain", "reserved", "sent", "rejected"])
        self.assertFalse((await self._run()).resumed)
        keys = [r["headers"]["idempotency-key"] for r in self.server.requests]
        self.assertEqual(len(keys), 6)
        self.assertEqual(len(set(keys[:5])), 1)
        self.assertNotEqual(keys[4], keys[5])

    async def test_pending_submit_timeout_retries_count_once(self):
        replies = [SeoulRouteError("timeout"), (500, None, None), (202, {"id": JOB}, None)]
        with patch.object(self.client, "_json", side_effect=replies) as send:
            with patch.object(self.client, "wait", return_value={"status": "succeeded", "asset_ids": [ASSET]}):
                await self._run()
        self.assertEqual(send.await_count, 3)
        self.assertEqual(len({c.kwargs["headers"]["idempotency-key"] for c in send.await_args_list}), 1)
        self.assertEqual(self._events(), ["reserved", "sent", "accepted", "downloaded"])

    async def test_concurrent_rejection_then_acceptance_resumes_without_post(self):
        from seoulroute_nodes import jobs
        for status, code in [(429, "media_queue_full"), (503, "media_intake_paused")]:
            with self.subTest(code=code):
                self.log = Path(self.tmp.name) / code
                async with self._rejected_with_pending(status, code) as (pending, release):
                    release.set()
                    accepted = await pending
                self.assertEqual(accepted.job_id, JOB)
                again = await self._run()
                rows = [json.loads(line) for line in (self.log / jobs.LOG_NAME).read_text().splitlines()]
                self.assertEqual(len({r["idempotency_key"] for r in rows}), 1)
                self.assertEqual([r["event"] for r in rows if r["event"] in ("rejected", "accepted")],
                                 ["rejected", "accepted"])
                self.assertEqual(len(self.server.requests), 2)
                self.assertEqual({r["headers"]["idempotency-key"] for r in self.server.requests},
                                 {rows[0]["idempotency_key"]})
                self.assertTrue(again.resumed)
                self.assertEqual(again.job_id, JOB)

    async def test_failed_job_allows_fresh_submission(self):
        for code in ("event_closed", "event_key_inactive", "payload_missing"):
            with self.subTest(code=code):
                self.log = Path(self.tmp.name) / code
                self.server.requests.clear()
                self.server.job_replies = [(200, {"task": {"status": "failed", "error": {"code": code}}})]
                with self.assertRaises(SeoulRouteError) as ctx:
                    await self._run()
                self.assertEqual(ctx.exception.code, code)
                self.assertFalse((await self._run()).resumed)
                self.assertEqual(len(self.server.requests), 2)
                self.assertEqual(len({r["headers"]["idempotency-key"] for r in self.server.requests}), 2)

    async def test_access_error_keeps_accepted_job(self):
        for status, code in [(401, "event_key_inactive"), (403, "event_closed"), (403, "event_key_on_hold"),
                             (403, "event_on_hold"), (403, "organization_suspended")]:
            for step in ("job", "download"):
                with self.subTest(step=step, code=code):
                    self.log = Path(self.tmp.name) / code / step
                    self.server.requests.clear()
                    self.server.statuses = ["succeeded"]
                    body = {"error": {"code": code}}
                    self.assertEqual(client_mod.map_error(status, body, scope="create").code, code)
                    if step == "job":
                        self.server.job_replies = [(status, body)]
                    else:
                        self.server.download_errors = [(status, code)]
                    with self.assertRaises(SeoulRouteError) as ctx:
                        await self._run()
                    self.assertEqual(ctx.exception.code, code)
                    self.assertEqual(ctx.exception.status, status)
                    self.assertEqual(ctx.exception.job_id, JOB)
                    self.assertEqual(len(self.server.requests), 1)
                    result = await self._run()
                    self.assertTrue(result.resumed)
                    self.assertEqual(result.job_id, JOB)
                    self.assertEqual(len(self.server.requests), 1)

    async def test_storage_failure_and_cancellation_keep_job_and_explain_seed(self):
        for state, code in [("failed", "storage_failed"), ("cancelled", "job_cancelled")]:
            with self.subTest(state=state):
                self.log = Path(self.tmp.name) / state
                self.server.requests.clear()
                self.server.job_replies = [(200, {"task": {"status": state, "error": {"code": code}}})] * 2
                for _ in range(2):
                    with self.assertRaises(SeoulRouteError) as ctx:
                        await self._run()
                    self.assertEqual(ctx.exception.code, code)
                    self.assertIn("seed", str(ctx.exception))
                self.assertEqual(len(self.server.requests), 1)

    async def test_download_retries_same_result_without_resubmitting(self):
        self.server.statuses = ["succeeded"]
        self.server.download_errors = [(429, "rate_limited"), (503, "media_unavailable")]
        with patch.object(client_mod, "interruptible_sleep", new_callable=AsyncMock) as sleep:
            result = await self._run()
        self.assertEqual([c.args[0] for c in sleep.await_args_list], [1, 2])
        self.assertEqual(self.server.downloads, [f"/v1/video/generations/{JOB}/content/{ASSET}"] * 3)
        self.assertEqual(result.path.read_bytes(), MP4)
        self.assertEqual(len(self.server.requests), 1)

    async def test_download_waits_as_long_as_server_asks(self):
        self.server.statuses = ["succeeded"]
        for header, waits in [("10", [10, 10]), ("9999", [30, 30]), ("0", [1, 2]), ("bad", [1, 2])]:
            with self.subTest(header=header):
                self.server.download_headers = {"Retry-After": header}
                self.server.download_errors = [(503, "media_unavailable")] * 2
                with patch.object(client_mod, "interruptible_sleep", new_callable=AsyncMock) as sleep:
                    await self._run()
                self.assertEqual([c.args[0] for c in sleep.await_args_list], waits)

    async def test_download_retry_limit_preserves_job(self):
        self.server.statuses = ["succeeded"]
        for status, code in [(429, "rate_limited"), (503, "media_unavailable")]:
            with self.subTest(status=status):
                self.server.downloads.clear()
                self.server.download_errors = [(status, code)] * 4
                with patch.object(client_mod, "interruptible_sleep", new_callable=AsyncMock) as sleep:
                    with self.assertRaises(SeoulRouteError) as ctx:
                        await self._run()
                self.assertEqual([c.args[0] for c in sleep.await_args_list], [1, 2, 4])
                self.assertEqual(ctx.exception.code, "result_unavailable")
                self.assertIn("Fetch", str(ctx.exception))
                self.assertEqual(ctx.exception.job_id, JOB)
                self.assertEqual(len(self.server.downloads), 4)
                self.assertFalse((self.log / "out.mp4.part").exists())
                self.assertTrue((await self._run()).resumed)
                self.assertEqual(len(self.server.requests), 1)

    async def test_interrupt_during_download_backoff_stops_gets(self):
        self.server.statuses = ["succeeded"]
        self.server.download_errors = [(429, "rate_limited")]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run(interrupted=lambda: bool(self.server.downloads))
        self.assertEqual(ctx.exception.code, "interrupted")
        self.assertEqual(ctx.exception.job_id, JOB)
        self.assertEqual(len(self.server.downloads), 1)
        self.assertEqual(len(self.server.requests), 1)

    async def test_rerun_after_success_redownloads_without_post(self):
        result = await self._run()
        self.assertEqual(result.job_id, JOB)
        self.assertFalse(result.resumed)
        self.server.statuses = ["succeeded"]
        again = await self._run()
        self.assertTrue(again.resumed)
        self.assertEqual(len(self.server.requests), 1)  # 캐시가 비어도 새 유료 작업을 만들지 않음

    async def test_rerun_after_wait_stop_resumes_without_post(self):
        self.server.statuses = ["running"]
        from seoulroute_nodes.flow import Hooks, generate
        with self.assertRaises(SeoulRouteError) as ctx:
            await generate(self.client, self.body, log_dir=self.log, timeout=0, dest=self.log / "o.mp4", hooks=Hooks())
        self.assertEqual(ctx.exception.code, "wait_timeout")
        self.assertEqual(len(self.server.requests), 1)
        self.server.statuses = ["succeeded"]
        result = await self._run()
        self.assertTrue(result.resumed)
        self.assertEqual(len(self.server.requests), 1)  # 두 번째 실행은 POST하지 않음

    async def test_rerun_after_uncertain_reuses_key(self):
        self.server.create_replies = [(503, None)] * 4
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.server.create_replies = [(202, None)]
        result = await self._run()
        self.assertTrue(result.resumed)
        keys = {r["headers"].get("idempotency-key") for r in self.server.requests}
        self.assertEqual(len(keys), 1)

    async def test_definite_rejection_allows_new_key(self):
        self.server.create_replies = [(402, {"error": {"code": "limit_exceeded", "message": "x"}})]
        with self.assertRaises(SeoulRouteError):
            await self._run()
        result = await self._run()
        self.assertFalse(result.resumed)
        keys = [r["headers"].get("idempotency-key") for r in self.server.requests]
        self.assertEqual(len(set(keys)), 2)


class NodePreflightTest(ServerCase):
    """ComfyUI 입출력만 대신하고 노드의 execute부터 가짜 서버까지 실행합니다."""

    @classmethod
    def setUpClass(cls):
        import importlib.util
        from types import SimpleNamespace
        # sys.modules를 복원할 때 NumPy 확장 모듈이 지워지지 않도록 먼저 불러옵니다.
        from seoulroute_nodes import images

        io = SimpleNamespace(ComfyNode=object, NodeOutput=lambda *args: args)
        api = SimpleNamespace(ComfyExtension=object, IO=io, InputImpl=SimpleNamespace(VideoFromFile=str))
        spec = importlib.util.spec_from_file_location("seoulroute_nodes.nodes",
                                                      Path(images.__file__).with_name("nodes.py"))
        nodes = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"comfy_api.latest": api,
                                      "typing_extensions": SimpleNamespace(override=lambda fn: fn)}):
            spec.loader.exec_module(nodes)
        nodes.SeoulRouteVideoGenerate.hidden = None
        cls.nodes = nodes

    async def asyncSetUp(self):
        await super().asyncSetUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        directory = Path(tmp.name)
        self.nodes.load_config = lambda: replace(self.config, config_dir=directory)
        self.nodes._download_path = lambda: directory / "out.mp4"

    async def _generate(self):
        return await self.nodes.SeoulRouteVideoGenerate.execute(self.body["model"], "a cat", 5, "720P", "16:9", 1)

    async def test_preflight_blocks_submission(self):
        for status, body, expected in [
            (200, {"data": [{"id": "other"}]}, "model_not_allowed"),
            (200, {"data": []}, "configuration_pending"),
            (503, {"error": {"code": "configuration_pending"}}, "configuration_pending"),
            (403, {"error": {"code": "event_on_hold"}}, "event_on_hold"),
            (500, {}, "server_error"),
            (200, {}, "unexpected_response"),
        ]:
            with self.subTest(expected=expected, status=status):
                self.server.catalog_reply = status, body
                with self.assertRaises(SeoulRouteError) as ctx:
                    await self._generate()
                self.assertEqual(ctx.exception.code, expected)
                if expected != "model_not_allowed":
                    self.assertIn("접수하지 않았습니다", str(ctx.exception))
                    self.assertIn("No new job was submitted", str(ctx.exception))
                self.assertEqual(self.server.requests, [])

    async def test_model_removed_from_settings_reaches_execute(self):
        node = self.nodes.SeoulRouteVideoGenerate
        self.assertIs(node.validate_inputs("removed-model", "720P"), True)
        self.assertIsInstance(node.validate_inputs("bad model\n", "720P"), str)
        self.config = replace(self.config, mode="general")
        with self.assertRaises(SeoulRouteError) as ctx:
            await node.execute("removed-model", "a cat", 5, "720P", "16:9", 1)
        self.assertEqual(ctx.exception.code, "model_not_allowed")
        self.assertEqual(self.server.requests, [])

    async def test_resume_skips_catalog_even_when_unavailable(self):
        self.server.catalog_reply = 200, {"data": [{"id": self.body["model"]}]}
        await self._generate()
        self.server.catalog_reply = 500, {}
        _, job_id, info = await self._generate()
        self.assertEqual(job_id, JOB)
        self.assertTrue(json.loads(info)["resumed"])
        self.assertEqual(self.server.catalog_queries, 1)
        self.assertEqual(len(self.server.requests), 1)


class ConfigTypeTest(unittest.TestCase):
    def test_models_wrong_types(self):
        from seoulroute_nodes.config import valid_models
        self.assertEqual(valid_models("abc"), ())
        self.assertEqual(valid_models(3), ())
        self.assertEqual(valid_models(["ok-1", 3, "bad model"]), ("ok-1",))

    def test_catalog_wrong_types(self):
        validate("x", duration=5, resolution="720P", ratio=None, first_frame=0, references=0, image_bytes=[],
                 capability={"duration": 5, "image_input": "text", "resolutions": "720P"})


class ReviewRound1bTest(ServerCase):
    """Neon 지적(2026-11-26) 회귀 시험입니다."""

    async def test_plain_429_is_retried_with_same_key(self):
        self.server.create_replies = [(429, {"error": {"code": "rate_limited", "message": "x"}}), (202, None)]
        accepted = await self.client.create(self.body, "comfyui:429")
        self.assertEqual(accepted["id"], JOB)
        self.assertEqual(len(self.server.requests), 2)

    async def test_nearly_exhausted_is_not_retried(self):
        self.server.create_replies = [(429, {"error": {"code": "event_budget_nearly_exhausted", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:ne")
        self.assertEqual(ctx.exception.code, "rate_limited")
        self.assertEqual(len(self.server.requests), 1)

    async def test_timeout_is_uncertain_then_retried(self):
        calls = {"n": 0}
        real = self.client._json

        async def flaky(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise SeoulRouteError("timeout")
            return await real(*a, **kw)
        self.client._json = flaky
        accepted = await self.client.create(self.body, "comfyui:to")
        self.assertEqual(accepted["id"], JOB)
        self.assertEqual({r["headers"].get("idempotency-key") for r in self.server.requests}, {"comfyui:to"})

    async def test_general_key_skips_model_catalog(self):
        self.client.config = Config(api_key=GENERAL_KEY, api_origin=self.config.api_origin, mode="general",
                                    max_image_bytes=1)
        self.assertEqual(await self.client.video_models(), [])

    async def test_download_redirect_and_404(self):
        async def redirect(request):
            raise web.HTTPFound("https://evil.example/")

        async def missing(request):
            return web.json_response({"error": {"code": "not_found", "message": "x"}}, status=404)
        app = web.Application()
        app.router.add_get("/v1/video/generations/{id}/content/{a}", redirect)
        app.router.add_get("/v1/video/generations/{id}/content", missing)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        try:
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(SeoulRouteError) as ctx:
                    await client.download(JOB, ASSET, Path(tmp) / "a.mp4")
                self.assertEqual(ctx.exception.code, "redirect_refused")
                with self.assertRaises(SeoulRouteError) as ctx:
                    await client.download(JOB, None, Path(tmp) / "b.mp4")
                self.assertEqual(ctx.exception.code, "not_found")
                self.assertEqual(ctx.exception.job_id, JOB)
        finally:
            await runner.cleanup()


class RequestR2VTest(unittest.TestCase):
    def test_reference_images_body_and_limits(self):
        body = build_body("happyhorse-1.1-r2v", "p", duration=5, resolution="720P", ratio="16:9", seed=None,
                          first_frame=None, references=["data:image/png;base64,AA", "data:image/png;base64,BB"])
        self.assertEqual([m["type"] for m in body["metadata"]["input"]["media"]], ["reference_image"] * 2)
        self.assertNotIn("seed", body["metadata"]["parameters"])
        cap = {"image_input": {"mode": "reference_images", "min": 1, "max": 2, "max_bytes": 10}}
        validate("m", duration=5, resolution="720P", ratio=None, first_frame=0, references=2, image_bytes=[5, 5], capability=cap)
        with self.assertRaises(SeoulRouteError) as ctx:
            validate("m", duration=5, resolution="720P", ratio=None, first_frame=0, references=3, image_bytes=[5] * 3, capability=cap)
        self.assertEqual(ctx.exception.code, "too_many_images")
        with self.assertRaises(SeoulRouteError) as ctx:
            validate("m", duration=5, resolution="720P", ratio=None, first_frame=0, references=1, image_bytes=[50], capability=cap)
        self.assertEqual(ctx.exception.code, "image_too_large")
        with self.assertRaises(SeoulRouteError) as ctx:
            validate("m", duration=5, resolution="720P", ratio=None, first_frame=1, references=1, image_bytes=[1, 1], capability=cap)
        self.assertEqual(ctx.exception.code, "image_conflicting")


class OriginTest(unittest.TestCase):
    def test_userinfo_and_port(self):
        self.assertIsNone(parse_api_origin("https://@example.com"))
        self.assertIsNone(parse_api_origin("http://:@127.0.0.1"))
        self.assertIsNone(parse_api_origin("https://example.com:99999"))
        self.assertEqual(parse_api_origin("https://example.com:8443"), "https://example.com:8443")


class ReviewRound2Test(ServerCase):
    """2라운드 지적(2026-11-26) 회귀 시험입니다."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()
        await super().asyncTearDown()

    async def _run(self, client=None):
        from seoulroute_nodes.flow import Hooks, generate
        return await generate(client or self.client, self.body, log_dir=self.log, timeout=60,
                              dest=self.log / "out.mp4", hooks=Hooks())

    async def test_definite_error_after_uncertain_keeps_the_key(self):
        self.server.create_replies = [(503, None), (402, {"error": {"code": "limit_exceeded", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.assertIn("limit_exceeded", str(ctx.exception))
        self.server.create_replies = [(202, None)]
        result = await self._run()
        self.assertTrue(result.resumed)
        self.assertEqual(len({r["headers"].get("idempotency-key") for r in self.server.requests}), 1)

    async def test_accepted_job_resumes_after_24h(self):
        from seoulroute_nodes import jobs
        self.server.statuses = ["running"]
        from seoulroute_nodes.flow import Hooks, generate
        with self.assertRaises(SeoulRouteError):
            await generate(self.client, self.body, log_dir=self.log, timeout=0, dest=self.log / "o.mp4", hooks=Hooks())
        lines = (self.log / "jobs.jsonl").read_text().splitlines()
        digest = json.loads(lines[0])["body_hash"]
        self.assertIsNotNone(jobs.find_open(self.log, digest, now=time_now() + 3 * 24 * 3600))
        self.assertIsNone(jobs.find_open(self.log, digest, now=time_now() + 8 * 24 * 3600))

    async def test_other_origin_does_not_resume(self):
        self.server.create_replies = [(503, None)] * 4
        with self.assertRaises(SeoulRouteError):
            await self._run()
        other = SeoulRouteClient(Config(api_key="B" * 43, api_origin=self.config.api_origin, mode="event",
                                        max_image_bytes=1), self.session)
        self.server.create_replies = [(202, None)]
        result = await self._run(other)
        self.assertFalse(result.resumed)




class ReviewRound2bTest(ServerCase):
    """2라운드 Codex·Grok·Neon 지적(2026-11-26) 회귀 시험입니다."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()
        await super().asyncTearDown()

    async def _run(self, **kw):
        from seoulroute_nodes.flow import Hooks, generate
        return await generate(self.client, self.body, log_dir=kw.pop("log", self.log), timeout=kw.pop("timeout", 60),
                              dest=self.log / "out.mp4", hooks=Hooks(**kw))

    async def test_unwritable_log_blocks_post(self):
        from seoulroute_nodes import jobs
        real = jobs.record
        jobs.record = lambda *a, **k: False
        try:
            with self.assertRaises(SeoulRouteError) as ctx:
                await self._run()
        finally:
            jobs.record = real
        self.assertEqual(ctx.exception.code, "job_log_unwritable")
        self.assertEqual(len(self.server.requests), 0)

    async def test_401_after_lost_reply_keeps_key(self):
        self.server.create_replies = [(500, None), (401, {"error": {"code": "unauthenticated", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.server.create_replies = [(202, None)]
        await self._run()
        self.assertEqual(len({r["headers"].get("idempotency-key") for r in self.server.requests}), 1)

    async def test_resumed_key_stays_uncertain_on_definite_error(self):
        self.server.create_replies = [(503, None)] * 4
        with self.assertRaises(SeoulRouteError):
            await self._run()
        self.server.create_replies = [(402, {"error": {"code": "limit_exceeded", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.server.create_replies = [(202, None)]
        await self._run()
        self.assertEqual(len({r["headers"].get("idempotency-key") for r in self.server.requests}), 1)

    async def test_unknown_code_does_not_close_record(self):
        self.server.create_replies = [(402, {"error": {"code": "brand_new_code", "message": "x"}})]
        with self.assertRaises(SeoulRouteError):
            await self._run()
        self.server.create_replies = [(202, None)]
        result = await self._run()
        self.assertTrue(result.resumed)

    async def test_job_forbidden_keeps_accepted_record(self):
        self.server.statuses = ["running"]
        with self.assertRaises(SeoulRouteError):
            await self._run(timeout=0)
        real = self.client.get

        async def forbidden(job_id, **kw):
            raise SeoulRouteError("job_forbidden", job_id=job_id)
        self.client.get = forbidden
        with self.assertRaises(SeoulRouteError):
            await self._run()
        self.client.get = real
        self.server.statuses = ["succeeded"]
        result = await self._run()
        self.assertTrue(result.resumed)
        self.assertEqual(len(self.server.requests), 1)

    async def test_retry_after_is_used(self):
        waits = []

        async def record_sleep(seconds, interrupted):
            waits.append(seconds)

        async def limited(request):
            self.server.requests.append({"headers": request.headers.copy(), "body": await request.text()})
            if len(self.server.requests) == 1:
                return web.json_response({"error": {"code": "rate_limited", "message": "x"}}, status=429,
                                         headers={"retry-after": "7"})
            return web.json_response({"id": JOB, "task_id": JOB, "status": "queued", "model": "m"}, status=202)
        app = web.Application()
        app.router.add_post("/v1/video/generations", limited)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        client_mod.interruptible_sleep = record_sleep
        try:
            await client.create(self.body, "comfyui:ra")
        finally:
            await runner.cleanup()
        self.assertEqual(waits, [7.0])

    async def test_field_that_is_a_key_is_hidden(self):
        for leaked in (EVENT_KEY.lower(), GENERAL_KEY, "a" * 43):
            self.server.requests.clear()
            self.server.create_replies = [(502, {"error": {"code": "media_upstream_rejected", "message": "x"},
                                                 "seoulroute": {"rejection": "other", "field": leaked,
                                                                "next_action": "contact_operator"}})]
            with self.assertRaises(SeoulRouteError) as ctx:
                await self.client.create(self.body, "comfyui:f")
            self.assertNotIn(leaked, str(ctx.exception))
        self.server.create_replies = [(502, {"error": {"code": "media_upstream_rejected", "message": "x"},
                                             "seoulroute": {"rejection": "invalid_request",
                                                            "field": "metadata.parameters.duration",
                                                            "next_action": "check_settings"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:f2")
        self.assertIn("metadata.parameters.duration", str(ctx.exception))

    async def test_job_status_branches(self):
        from seoulroute_nodes.flow import Hooks, wait_and_download
        cases = [({"status": "failed", "error_code": "outcome_unknown"}, "job_outcome_unknown"),
                 ({"status": "failed", "error_code": "media_failed"}, "job_failed"),
                 ({"status": "cancelled"}, "job_cancelled"),
                 ({"status": "succeeded", "asset_ids": [], "content": None}, "no_result")]
        for task, code in cases:
            async def fake_wait(job_id, **kw):
                return task
            self.client.wait = fake_wait
            with self.assertRaises(SeoulRouteError) as ctx:
                await wait_and_download(self.client, JOB, timeout=1, dest=self.log / "x.mp4", hooks=Hooks())
            self.assertEqual(ctx.exception.code, code)
            self.assertEqual(ctx.exception.job_id, JOB)

    async def test_download_disk_error_keeps_job_id(self):
        blocked = self.log / "file"
        blocked.write_text("x")
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.download(JOB, ASSET, blocked / "sub" / "x.mp4")
        self.assertEqual(ctx.exception.code, "download_failed")
        self.assertEqual(ctx.exception.job_id, JOB)

    async def test_poll_failures_surface_last_error(self):
        async def broken(job_id, **kw):
            raise SeoulRouteError("unexpected_response")
        self.client.get = broken
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.wait(JOB, timeout=600)
        self.assertEqual(ctx.exception.code, "unexpected_response")
        self.assertEqual(ctx.exception.job_id, JOB)


class JobsLogTest(unittest.TestCase):
    def test_broken_lines_and_windows(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            jobs.record(d, "reserved", idempotency_key="k1", body_hash="h")
            # 보내지 않은 키는 기간과 상관없이 그대로 다시 씁니다
            self.assertFalse(jobs.find_open(d, "h", now=time_now() + 99 * 24 * 3600)["sent"])
            jobs.record(d, "sent", idempotency_key="k1", body_hash="h")
            with (d / "jobs.jsonl").open("a") as fh:
                fh.write("{not json")  # 줄바꿈 없이 끊긴 기록
            t0 = time_now()
            self.assertTrue(jobs.find_open(d, "h", now=t0)["sent"])
            self.assertIsNone(jobs.find_open(d, "h", now=t0 + 7 * 24 * 3600 + 5))
            # 7일은 마지막으로 보낸 시각부터 셉니다. 실행 안의 재전송이 끝난 시각도 포함하고, 창 끝에 다시 보낸 요청의 답을 잃어도 새 키를 만들지 않습니다
            with (d / "jobs.jsonl").open("a") as fh:
                fh.write("\n" + json.dumps({"t": int(t0) + 6 * 24 * 3600, "event": "sent", "idempotency_key": "k1",
                                            "body_hash": "h"}) + "\n")
            self.assertEqual(jobs.find_open(d, "h", now=t0 + 8 * 24 * 3600)["idempotency_key"], "k1")
            self.assertIsNone(jobs.find_open(d, "h", now=t0 + 14 * 24 * 3600))
            jobs.record(d, "accepted", idempotency_key="k1", body_hash="h", job_id=JOB)
            self.assertEqual(jobs.find_open(d, "h", now=t0 + 6 * 24 * 3600)["job_id"], JOB)
            self.assertIsNone(jobs.find_open(d, "h", now=t0 + 8 * 24 * 3600))
            jobs.record(d, "failed", idempotency_key="k1", body_hash="h", job_id=JOB)
            self.assertIsNone(jobs.find_open(d, "h"))
            # 끊긴 줄 뒤의 기록도 따로 읽힙니다
            self.assertEqual((d / "jobs.jsonl").read_text().count('"event": "sent"'), 2)

    def test_invalid_utf8_line_is_skipped(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "jobs.jsonl").write_bytes(b"\xff\xfe broken\n")
            jobs.record(d, "reserved", idempotency_key="k2", body_hash="h2")
            self.assertEqual(jobs.find_open(d, "h2")["idempotency_key"], "k2")

    def test_unreadable_log_raises(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "jobs.jsonl").mkdir()  # 읽을 수 없는 기록
            with self.assertRaises(jobs.JobLogError):
                jobs.find_open(d, "h")

    def test_lock_is_exclusive(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            first = jobs.FileLock(d)
            first.acquire()
            second = jobs.FileLock(d, timeout=0.2)
            with self.assertRaises(jobs.JobLogError):
                second.acquire()
            first.release()
            second.acquire()
            second.release()


class ReviewRound3Test(ServerCase):
    """3라운드 지적(2026-12-01) 회귀 시험입니다."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.tmp = tempfile.TemporaryDirectory()
        self.log = Path(self.tmp.name)

    async def asyncTearDown(self):
        self.tmp.cleanup()
        await super().asyncTearDown()

    async def _run(self, log="default"):
        from seoulroute_nodes.flow import Hooks, generate
        return await generate(self.client, self.body, log_dir=self.log if log == "default" else log, timeout=60,
                              dest=self.log / "out.mp4", hooks=Hooks())

    async def test_no_log_dir_blocks_post(self):
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run(log=None)
        self.assertEqual(ctx.exception.code, "job_log_unwritable")
        self.assertEqual(len(self.server.requests), 0)

    async def test_unreadable_log_blocks_post(self):
        (self.log / "jobs.jsonl").mkdir()
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "job_log_unwritable")
        self.assertEqual(len(self.server.requests), 0)

    async def test_upstream_rejected_after_uncertain_closes(self):
        self.server.create_replies = [(500, None), (502, {"error": {"code": "media_upstream_rejected", "message": "x"}})]
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "media_upstream_rejected")
        self.server.create_replies = [(202, None)]
        await self._run()
        self.assertEqual(len({r["headers"].get("idempotency-key") for r in self.server.requests}), 2)

    async def test_status_mapped_code_does_not_close(self):
        # 402에 계약상 불확실 코드가 오면 HTTP 상태로 추정한 limit_exceeded로 닫지 않습니다
        self.server.create_replies = [(402, {"error": {"code": "outcome_unknown", "message": "x"}})] * 4
        with self.assertRaises(SeoulRouteError) as ctx:
            await self._run()
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.server.create_replies = [(202, None)]
        result = await self._run()
        self.assertTrue(result.resumed)
        self.assertEqual(len({r["headers"].get("idempotency-key") for r in self.server.requests}), 1)

    async def test_outcome_unknown_job_is_not_recreated(self):
        from seoulroute_nodes.flow import Hooks, generate
        real_wait = self.client.wait

        async def unknown(job_id, **kw):
            return {"status": "failed", "error_code": "outcome_unknown"}
        self.client.wait = unknown
        for _ in range(2):
            with self.assertRaises(SeoulRouteError) as ctx:
                await self._run()
            self.assertEqual(ctx.exception.code, "job_outcome_unknown")
        self.client.wait = real_wait
        self.assertEqual(len(self.server.requests), 1)

    async def test_nan_retry_after_is_ignored(self):
        self.assertIsNone(client_mod._retry_after({"retry-after": "nan"}))
        self.assertIsNone(client_mod._retry_after({"retry-after": "inf"}))
        self.assertEqual(client_mod._retry_after({"retry-after": "3"}), 3.0)

    async def test_download_errors_keep_job_id_and_require_mp4(self):
        async def big_error(request):
            return web.Response(status=500, body=b"x" * (client_mod.JSON_LIMIT + 10), content_type="application/json")

        async def webm(request):
            return web.Response(body=b"abc", content_type="video/webm")
        app = web.Application()
        app.router.add_get("/v1/video/generations/{id}/content", big_error)
        app.router.add_get("/v1/video/generations/{id}/content/{a}", webm)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        client = SeoulRouteClient(Config(api_key=EVENT_KEY, api_origin=f"http://127.0.0.1:{port}", mode="event",
                                         max_image_bytes=1), self.session)
        try:
            for asset in (None, ASSET):
                with self.assertRaises(SeoulRouteError) as ctx:
                    await client.download(JOB, asset, self.log / "x.mp4")
                self.assertEqual(ctx.exception.job_id, JOB)
        finally:
            await runner.cleanup()


class OutputTest(unittest.TestCase):
    def test_encode_png_shrinks(self):
        import numpy as np
        from seoulroute_nodes.images import encode_png, tensor_to_pils
        img = tensor_to_pils(np.random.rand(1, 600, 600, 3).astype("float32"))[0]
        big = encode_png(img, 10 * 1024 * 1024)
        small = encode_png(img, len(big) // 3)
        self.assertLessEqual(len(small), len(big) // 3)
        with self.assertRaises(SeoulRouteError):
            encode_png(img, 100)

    def test_describe_model_filters_values(self):
        from seoulroute_nodes import request
        from seoulroute_nodes.display import describe_model, describe_usage
        self.assertIsNone(request._strings("720P"))
        self.assertEqual(request._strings(["720P", EVENT_KEY + EVENT_KEY, 3]), ["720P"])
        line = describe_model({"id": "m", "duration": {"min": True, "max": 5}, "resolutions": "720P",
                               "ratios": ["16:9", "<script>"], "image_input": {"mode": ["x"], "max_bytes": True}})
        self.assertIn("None~5s", line)
        self.assertNotIn("7/2/0", line)
        self.assertNotIn("<script>", line)
        self.assertEqual(describe_usage({"limit": "100", "usage_remaining": EVENT_KEY, "usage_pending": True,
                                         "usage_updated_at": "2026-11-26T12:00:00+09:00"}),
                         ["한도 / limit: 100 KRW", "사용액 / usage: 미확인 / unknown",
                          "남은 한도 / usage_remaining: 미확인 / unknown",
                          "미반영 요청이 있어 사용액이 늘어날 수 있습니다. Pending requests may increase usage.",
                          "usage_updated_at: 2026-11-26T12:00:00+09:00"])

    def test_origin_edge_cases(self):
        self.assertEqual(parse_api_origin("https://example.com:443"), "https://example.com")
        self.assertEqual(parse_api_origin("http://127.0.0.1:80"), "http://127.0.0.1")
        self.assertIsNone(parse_api_origin("https://example.com:"))
        self.assertIsNone(parse_api_origin("https://example.com:0"))
        self.assertIsNone(parse_api_origin("https://exa mple.com"))

    def test_blank_env_does_not_hide_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "config.json").write_text(json.dumps({"api_key": EVENT_KEY}))
            cfg = load_config({"SEOULROUTE_API_KEY": "  ", "SEOULROUTE_CONFIG_DIR": tmp})
            self.assertEqual(cfg.mode, "event")


class CopilotReviewTest(ServerCase):
    """Copilot 리뷰(PR #1) 회귀 시험입니다."""

    async def test_oversized_202_is_uncertain(self):
        calls = {"n": 0}
        real = self.client._json

        async def huge(*a, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                raise SeoulRouteError("unexpected_response")
            return await real(*a, **kw)
        self.client._json = huge
        accepted = await self.client.create(self.body, "comfyui:big")
        self.assertEqual(accepted["id"], JOB)

    async def test_outcome_unknown_402_is_uncertain(self):
        self.server.create_replies = [(402, {"error": {"code": "outcome_unknown", "message": "x"}})] * 4
        with self.assertRaises(SeoulRouteError) as ctx:
            await self.client.create(self.body, "comfyui:ou")
        self.assertEqual(ctx.exception.code, "create_uncertain")
        self.assertIn("comfyui:ou", str(ctx.exception))


class JobsPerKeyTest(unittest.TestCase):
    def test_pending_submit_counts_per_key(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)

            def log(key, event, **fields):
                jobs.record(d, event, idempotency_key=key, body_hash="h", **fields)

            log("single", "sent")
            log("single", "rejected", code="media_queue_full")
            self.assertIsNone(jobs.find_open(d, "h"))
            log("pair", "sent")
            log("pair", "sent")
            log("pair", "rejected", code="media_queue_full")
            log("other", "sent")
            log("other", "rejected", code="media_intake_paused")
            state = jobs.find_open(d, "h")
            self.assertIsNotNone(state)
            self.assertEqual(state["idempotency_key"], "pair")
            self.assertIsNone(jobs.find_open(d, "h", now=state["t_sent"] + jobs.RESUME_WINDOW + 1))
            log("pair", "rejected", code="rate_limited")
            self.assertIsNone(jobs.find_open(d, "h"))

    def test_pending_submit_exhaustion_preserves_known_job(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            fields = dict(idempotency_key="same", body_hash="h")
            jobs.record(d, "sent", **fields)
            jobs.record(d, "accepted", job_id=JOB, **fields)
            jobs.record(d, "rejected", code="media_upstream_rejected", **fields)
            self.assertEqual(jobs.find_open(d, "h")["job_id"], JOB)

    def test_late_job_id_reopens_rejection_but_not_failure(self):
        from seoulroute_nodes import jobs
        for event in ("accepted", "downloaded"):
            with self.subTest(event=event), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp)
                fields = dict(idempotency_key="same", body_hash="h")
                jobs.record(d, "rejected", **fields)
                jobs.record(d, event, job_id=JOB, **fields)
                self.assertEqual(jobs.find_open(d, "h")["job_id"], JOB)
                jobs.record(d, "failed", job_id=JOB, **fields)
                jobs.record(d, "rejected", **fields)
                jobs.record(d, event, job_id=JOB, **fields)
                self.assertIsNone(jobs.find_open(d, "h"))

    def test_old_key_terminal_event_does_not_clear_new_key(self):
        from seoulroute_nodes import jobs
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            jobs.record(d, "reserved", idempotency_key="old", body_hash="h")
            jobs.record(d, "sent", idempotency_key="old", body_hash="h")
            jobs.record(d, "accepted", idempotency_key="old", body_hash="h", job_id=JOB)
            jobs.record(d, "reserved", idempotency_key="new", body_hash="h")
            jobs.record(d, "sent", idempotency_key="new", body_hash="h")
            jobs.record(d, "accepted", idempotency_key="new", body_hash="h", job_id="vj_00000000-0000-4000-8000-000000000009")
            jobs.record(d, "failed", idempotency_key="old", body_hash="h", job_id=JOB)  # 늦게 도착한 옛 키 종료
            state = jobs.find_open(d, "h")
            self.assertEqual(state["idempotency_key"], "new")
            self.assertEqual(state["job_id"], "vj_00000000-0000-4000-8000-000000000009")


def time_now():
    import time
    return time.time()


if __name__ == "__main__":
    unittest.main()
