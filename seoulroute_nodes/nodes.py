"""ComfyUI V3 노드 정의입니다. 실행 흐름은 flow.py에 있습니다."""

from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import aiohttp
from typing_extensions import override

from comfy_api.latest import ComfyExtension, InputImpl, IO

from .client import JOB_ID, SeoulRouteClient
from .config import extra_models_from_file, load_config
from .errors import SeoulRouteError
from .flow import Hooks, generate, wait_and_download
from .images import encode_png, tensor_to_pils, to_data_uri
from .messages import text
from .request import RATIOS, RESOLUTIONS, build_body, model_list, validate

CATEGORY = "SeoulRoute/video"
MAX_REFERENCES = 9


def _interrupted() -> bool:
    try:
        import comfy.model_management as mm

        return mm.processing_interrupted()
    except Exception:
        return False


def _hooks(node_id: str | None) -> Hooks:
    def progress(message: str) -> None:
        if not node_id:
            return
        try:
            from server import PromptServer

            PromptServer.instance.send_progress_text(message, node_id)
        except Exception:
            pass

    return Hooks(interrupted=_interrupted, progress=progress)


def _download_path() -> Path:
    """ComfyUI 임시 폴더에 받습니다. 이 폴더는 ComfyUI가 시작할 때 비웁니다."""
    try:
        import folder_paths

        base = Path(folder_paths.get_temp_directory())
    except Exception:
        import tempfile

        base = Path(tempfile.gettempdir())
    return base / "seoulroute" / f"{uuid.uuid4()}.mp4"


def _batch_size(images) -> int:
    if images is None:
        return 0
    shape = getattr(images, "shape", None)
    return int(shape[0]) if shape is not None and len(shape) == 4 else 1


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
                "Each new set of inputs creates a paid job; running again with unchanged inputs reuses the same job. "
                "서울라우트 API로 동영상을 만듭니다. 입력이 바뀔 때마다 새 유료 작업이 생깁니다."
            ),
            inputs=[
                IO.Combo.Input("model", options=models, default=models[0],
                               tooltip="t2v: text only, i2v: connect first_frame, r2v: connect reference_images"),
                IO.String.Input("prompt", multiline=True, default=""),
                IO.Int.Input("duration", default=5, min=1, max=60, step=1, tooltip="Seconds. 길이(초)"),
                IO.Combo.Input("resolution", options=list(RESOLUTIONS), default="720P"),
                IO.Combo.Input("ratio", options=list(RATIOS), default="16:9",
                               tooltip="auto: let the model decide (use with first_frame)"),
                IO.Int.Input("seed", default=0, min=0, max=2147483647,
                             control_after_generate=IO.ControlAfterGenerate.fixed,
                             tooltip="Fixed by default. Changing the seed creates a new paid job."),
                IO.Int.Input("timeout_minutes", default=15, min=1, max=60, advanced=True,
                             tooltip="Stop waiting after this. The job keeps running; run again or use the Fetch node."),
                IO.Image.Input("first_frame", optional=True, tooltip="i2v first frame, one image. 첫 장면 이미지 한 장"),
                IO.Image.Input("reference_images", optional=True,
                               tooltip="r2v reference images (batch, up to 9). 참고 이미지(배치)"),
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
        hooks = _hooks(cls.hidden.unique_id if cls.hidden else None)

        # 변환 전에 장수와 프롬프트부터 봅니다. 큰 배치를 PNG로 만든 뒤 거절하지 않게 하려는 것입니다.
        if not prompt.strip():
            raise SeoulRouteError("prompt_required")
        if _batch_size(first_frame) > 1:
            raise SeoulRouteError("first_frame_batch")
        if _batch_size(reference_images) > MAX_REFERENCES:
            raise SeoulRouteError("too_many_images", detail=f"max: {MAX_REFERENCES}")
        ratio_value = None if ratio == "auto" else ratio

        async with aiohttp.ClientSession() as session:
            client = SeoulRouteClient(config, session)
            capability = None
            try:
                for m in await client.video_models():
                    if m.get("id") == model:
                        capability = m
            except SeoulRouteError:
                # 조건을 못 받으면 서버 검사에 맡깁니다. 서버는 접수할 때 판본 조건을 다시 검사합니다
                capability = None
            max_bytes = config.max_image_bytes
            rule = capability.get("image_input") if isinstance(capability, dict) else None
            if isinstance(rule, dict) and isinstance(rule.get("max_bytes"), int) and not isinstance(rule["max_bytes"], bool):
                max_bytes = min(max_bytes, rule["max_bytes"])

            def encode_all(images) -> list[bytes]:
                return [encode_png(img, max_bytes) for img in tensor_to_pils(images)]

            # PNG 최적화는 오래 걸릴 수 있어 이벤트 루프 밖에서 합니다
            first_png = await asyncio.to_thread(encode_all, first_frame)
            ref_png = await asyncio.to_thread(encode_all, reference_images)
            if first_png and (model.endswith("-i2v") or (capability is not None and capability.get("ratios") is None)):
                ratio_value = None  # 첫 장면 이미지의 비율을 따르는 모델입니다
            validate(model, duration=duration, resolution=resolution, ratio=ratio_value,
                     first_frame=len(first_png), references=len(ref_png),
                     image_bytes=[len(b) for b in first_png + ref_png], capability=capability)
            body = build_body(model, prompt, duration=duration, resolution=resolution, ratio=ratio_value, seed=seed,
                              first_frame=to_data_uri(first_png[0]) if first_png else None,
                              references=[to_data_uri(b) for b in ref_png])
            result = await generate(client, body, log_dir=config.config_dir, timeout=timeout_minutes * 60,
                                    dest=_download_path(), hooks=hooks)

        info = json.dumps({"job_id": result.job_id, "model": model, "duration": duration, "resolution": resolution,
                           "ratio": ratio_value, "seed": seed, "bytes": result.size, "resumed": result.resumed},
                          ensure_ascii=False)
        return IO.NodeOutput(InputImpl.VideoFromFile(str(result.path)), result.job_id, info)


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
        hooks = _hooks(cls.hidden.unique_id if cls.hidden else None)
        dest = _download_path()
        async with aiohttp.ClientSession() as session:
            client = SeoulRouteClient(config, session)
            size = await wait_and_download(client, job_id, timeout=timeout_minutes * 60, dest=dest, hooks=hooks)
        info = json.dumps({"job_id": job_id, "bytes": size})
        return IO.NodeOutput(InputImpl.VideoFromFile(str(dest)), info)


def describe_model(m: dict) -> str:
    dur = m.get("duration") if isinstance(m.get("duration"), dict) else {}
    res = "/".join(str(r) for r in (m.get("resolutions") or []) if isinstance(r, str))
    ratios = "/".join(str(r) for r in (m.get("ratios") or []) if isinstance(r, str)) or "-"
    line = f"model {m['id']}: {dur.get('min')}~{dur.get('max')}s, {res}, ratios {ratios}"
    rule = m.get("image_input")
    if isinstance(rule, dict):
        mb = rule.get("max_bytes")
        size = f", <= {mb // (1024 * 1024)}MB" if isinstance(mb, int) else ""
        line += f", images {rule.get('mode')} {rule.get('min')}~{rule.get('max')}{size}"
    else:
        line += ", text only"
    return line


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
                    if isinstance(usage.get(k), (str, int, float)):
                        lines.append(f"{k}: {usage[k]}")
                lines.extend(describe_model(m) for m in await client.video_models())
            else:
                lines.append(text("usage_general_key"))
        out = "\n".join(lines)
        return IO.NodeOutput(out, ui={"text": (out,)})


class SeoulRouteExtension(ComfyExtension):
    @override
    async def get_node_list(self) -> list[type[IO.ComfyNode]]:
        return [SeoulRouteVideoGenerate, SeoulRouteVideoFetch, SeoulRouteAccount]


async def comfy_entrypoint() -> SeoulRouteExtension:
    return SeoulRouteExtension()
