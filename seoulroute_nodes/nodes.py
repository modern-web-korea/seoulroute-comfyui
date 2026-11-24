"""ComfyUI V3 노드 정의입니다."""

from __future__ import annotations

import io
import json
import uuid

import aiohttp
from typing_extensions import override

from comfy_api.latest import ComfyExtension, InputImpl, IO

from . import jobs
from .client import JOB_ID, SeoulRouteClient
from .config import extra_models_from_file, load_config
from .errors import SeoulRouteError
from .images import encode_png, tensor_to_pils, to_data_uri
from .request import RATIOS, RESOLUTIONS, build_body, model_list, validate

CATEGORY = "SeoulRoute/video"


def _interrupted() -> bool:
    try:
        import comfy.model_management as mm

        return mm.processing_interrupted()
    except Exception:
        return False


def _progress(node_id: str | None, message: str) -> None:
    if not node_id:
        return
    try:
        from server import PromptServer

        PromptServer.instance.send_progress_text(message, node_id)
    except Exception:
        pass


def _tick(node_id: str | None, job_id: str):
    def on_tick(status: str, elapsed: float) -> None:
        _progress(node_id, f"SeoulRoute: {status}, {int(elapsed)}s\njob_id: {job_id}")

    return on_tick


def _video(data: bytes):
    return InputImpl.VideoFromFile(io.BytesIO(data))


async def _wait_and_download(client: SeoulRouteClient, job_id: str, timeout: float, node_id: str | None) -> bytes:
    task = await client.wait(job_id, timeout=timeout, interrupted=_interrupted, on_tick=_tick(node_id, job_id))
    status = task["status"]
    if status == "failed":
        code = (task.get("error") or {}).get("code")
        raise SeoulRouteError("job_outcome_unknown" if code == "outcome_unknown" else "job_failed",
                              job_id=job_id, detail=f"error: {code}" if code else None)
    if status == "cancelled":
        raise SeoulRouteError("job_cancelled", job_id=job_id)
    results = task.get("results") or []
    asset_id = results[0].get("id") if results and isinstance(results[0], dict) else None
    if asset_id is None and not task.get("content"):
        raise SeoulRouteError("no_result", job_id=job_id)
    _progress(node_id, f"SeoulRoute: downloading\njob_id: {job_id}")
    return await client.download(job_id, asset_id, interrupted=_interrupted)


class SeoulRouteVideoGenerate(IO.ComfyNode):
    @classmethod
    def define_schema(cls) -> IO.Schema:
        models = model_list(extra_models_from_file())
        return IO.Schema(
            node_id="SeoulRoute_VideoGenerate",
            display_name="SeoulRoute Video",
            category=CATEGORY,
            description=(
                "Create a video with the SeoulRoute API. Set SEOULROUTE_API_KEY before starting ComfyUI. "
                "Each run creates a new paid job. "
                "서울라우트 API로 동영상을 만듭니다. 실행할 때마다 새 유료 작업이 생깁니다."
            ),
            inputs=[
                IO.Combo.Input("model", options=models, default=models[0],
                               tooltip="t2v: text only, i2v: connect first_frame, r2v: connect reference_images"),
                IO.String.Input("prompt", multiline=True, default=""),
                IO.Int.Input("duration", default=5, min=1, max=60, step=1, tooltip="Seconds. 길이(초)"),
                IO.Combo.Input("resolution", options=list(RESOLUTIONS), default="720P"),
                IO.Combo.Input("ratio", options=list(RATIOS), default="16:9",
                               tooltip="auto: let the model decide (usually with first_frame)"),
                IO.Int.Input("seed", default=0, min=0, max=2147483647,
                             control_after_generate=IO.ControlAfterGenerate.fixed,
                             tooltip="Fixed by default so re-queuing does not create a new paid job."),
                IO.Int.Input("timeout_minutes", default=15, min=1, max=60, advanced=True,
                             tooltip="Stop waiting after this. The job keeps running; use the Fetch node."),
                IO.Image.Input("first_frame", optional=True, tooltip="i2v first frame. 첫 장면 이미지"),
                IO.Image.Input("reference_images", optional=True,
                               tooltip="r2v reference images (batch). 참고 이미지(배치)"),
            ],
            outputs=[
                IO.Video.Output(display_name="video"),
                IO.String.Output(display_name="job_id"),
                IO.String.Output(display_name="info"),
            ],
            hidden=[IO.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, model: str, prompt: str, duration: int, resolution: str, ratio: str, seed: int,
                      timeout_minutes: int = 15, first_frame=None, reference_images=None) -> IO.NodeOutput:
        config = load_config()
        node_id = cls.hidden.unique_id if cls.hidden else None

        firsts = tensor_to_pils(first_frame)[:1]
        refs = tensor_to_pils(reference_images)
        first_png = [encode_png(img, config.max_image_bytes) for img in firsts]
        ref_png = [encode_png(img, config.max_image_bytes) for img in refs]
        ratio_value = None if ratio == "auto" else ratio

        timeout = aiohttp.ClientTimeout(total=None)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            client = SeoulRouteClient(config, session)
            capability = None
            try:
                for m in await client.video_models():
                    if m.get("id") == model:
                        capability = m
            except SeoulRouteError:
                capability = None  # 조건을 못 받으면 서버 검사에 맡깁니다
            validate(model, duration=duration, resolution=resolution, ratio=ratio_value,
                     first_frame=len(first_png), references=len(ref_png),
                     image_bytes=[len(b) for b in first_png + ref_png], capability=capability)
            body = build_body(model, prompt, duration=duration, resolution=resolution, ratio=ratio_value, seed=seed,
                              first_frame=to_data_uri(first_png[0]) if first_png else None,
                              references=[to_data_uri(b) for b in ref_png])

            idem = f"comfyui:{uuid.uuid4()}"
            jobs.record(config.config_dir, "submitting", idempotency_key=idem, model=model, duration=duration)
            _progress(node_id, "SeoulRoute: submitting")
            accepted = await client.create(
                body, idem, interrupted=_interrupted,
                on_retry=lambda n, code: _progress(node_id, f"SeoulRoute: retrying submit ({n}, {code})"))
            job_id = accepted["id"]
            jobs.record(config.config_dir, "accepted", idempotency_key=idem, job_id=job_id, model=model)

            data = await _wait_and_download(client, job_id, timeout_minutes * 60, node_id)
            jobs.record(config.config_dir, "downloaded", job_id=job_id, bytes=len(data))

        info = json.dumps({"job_id": job_id, "model": model, "duration": duration, "resolution": resolution,
                           "ratio": ratio_value, "seed": seed, "bytes": len(data)}, ensure_ascii=False)
        _progress(node_id, f"SeoulRoute: done\njob_id: {job_id}")
        return IO.NodeOutput(_video(data), job_id, info)


class SeoulRouteVideoFetch(IO.ComfyNode):
    @classmethod
    def define_schema(cls) -> IO.Schema:
        return IO.Schema(
            node_id="SeoulRoute_VideoFetch",
            display_name="SeoulRoute Video (Fetch)",
            category=CATEGORY,
            description=(
                "Get the result of a job that was already accepted. Does not create a new job or cost anything. "
                "이미 접수된 작업의 결과를 받습니다. 새 작업을 만들지 않습니다."
            ),
            inputs=[
                IO.String.Input("job_id", default="", tooltip="vj_..."),
                IO.Int.Input("timeout_minutes", default=15, min=1, max=60),
            ],
            outputs=[IO.Video.Output(display_name="video"), IO.String.Output(display_name="info")],
            hidden=[IO.Hidden.unique_id],
        )

    @classmethod
    async def execute(cls, job_id: str, timeout_minutes: int = 15) -> IO.NodeOutput:
        job_id = job_id.strip()
        if not JOB_ID.fullmatch(job_id):
            raise SeoulRouteError("invalid_job_id")
        config = load_config()
        node_id = cls.hidden.unique_id if cls.hidden else None
        async with aiohttp.ClientSession() as session:
            client = SeoulRouteClient(config, session)
            data = await _wait_and_download(client, job_id, timeout_minutes * 60, node_id)
        info = json.dumps({"job_id": job_id, "bytes": len(data)})
        return IO.NodeOutput(_video(data), info)


class SeoulRouteAccount(IO.ComfyNode):
    @classmethod
    def define_schema(cls) -> IO.Schema:
        return IO.Schema(
            node_id="SeoulRoute_Account",
            display_name="SeoulRoute Usage & Models",
            category=CATEGORY,
            description=(
                "Show the remaining limit (event key) and the video models this key can use. Free. "
                "남은 한도(행사 키)와 쓸 수 있는 모델을 보여 줍니다. 비용이 들지 않습니다."
            ),
            inputs=[IO.Int.Input("refresh", default=0, min=0, max=1000000,
                                 control_after_generate=IO.ControlAfterGenerate.increment)],
            outputs=[IO.String.Output(display_name="info")],
            is_output_node=True,
        )

    @classmethod
    async def execute(cls, refresh: int = 0) -> IO.NodeOutput:
        config = load_config()
        lines = [f"key: {config.mode}", f"api: {config.api_origin}"]
        async with aiohttp.ClientSession() as session:
            client = SeoulRouteClient(config, session)
            if config.mode == "event":
                usage = await client.event_usage()
                for k in ("limit", "usage_remaining", "usage_pending", "usage_updated_at"):
                    if k in usage:
                        lines.append(f"{k}: {usage[k]}")
                for m in await client.video_models():
                    dur = m.get("duration") or {}
                    lines.append(f"model {m['id']}: {dur.get('min')}~{dur.get('max')}s, "
                                 f"{'/'.join(m.get('resolutions') or [])}, ratios {'/'.join(m.get('ratios') or []) or '-'}")
            else:
                from .messages import text

                lines.append(text("usage_general_key"))
        out = "\n".join(lines)
        return IO.NodeOutput(out, ui={"text": (out,)})


class SeoulRouteExtension(ComfyExtension):
    @override
    async def get_node_list(self) -> list[type[IO.ComfyNode]]:
        return [SeoulRouteVideoGenerate, SeoulRouteVideoFetch, SeoulRouteAccount]


async def comfy_entrypoint() -> SeoulRouteExtension:
    return SeoulRouteExtension()
