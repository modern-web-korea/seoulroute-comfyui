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
from .config import MODEL_ID, load_config, video_menu_settings
from .display import describe_model, describe_usage
from .errors import SeoulRouteError
from .flow import Hooks, find_previous, generate, wait_and_download
from .images import encode_png, tensor_to_pils, to_data_uri
from .messages import text
from .request import RATIOS, build_body, check_public_selection, validate, video_menu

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
    def validate_inputs(cls, model=None, resolution=None) -> bool | str:
        # 예전 워크플로우도 실행 단계에서 이미 접수한 작업을 찾을 수 있어야 합니다.
        # 기존 선택지까지 여기서 받고 새 접수에만 현재 공개 조건을 적용합니다.
        _, extra = video_menu_settings()
        models, resolutions = video_menu(False, extra)
        # 설정에서 뺀 모델도 이미 접수한 작업은 받아야 하므로 여기서는 형식만 봅니다
        if model is not None and model not in models and not MODEL_ID.fullmatch(str(model)):
            return text("model_not_allowed")
        if resolution is not None and resolution not in resolutions:
            return text("invalid_media_input")
        return True

    @classmethod
    def define_schema(cls) -> IO.Schema:
        public, extra = video_menu_settings()
        models, resolutions = video_menu(public, extra)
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
                               tooltip=("콘솔 키는 영상 권한이 필요합니다. t2v는 글만 입력하세요. "
                                        "Console keys need video access. Use text only for t2v." if public else
                                        "t2v: text only, i2v: connect first_frame, r2v: connect reference_images")),
                IO.String.Input("prompt", multiline=True, default=""),
                IO.Int.Input("duration", default=3 if public else 5, min=1, max=60, step=1,
                             tooltip="Seconds. Check the allowed range for your key. 키에 허용된 길이(초)를 확인하세요."),
                IO.Combo.Input("resolution", options=resolutions, default="720P"),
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
                IO.Boolean.Input("watermark", default=False, optional=True,
                                 tooltip="Ask for a visible AI watermark. Your organization's setting may add one even "
                                         "when this is off. AI 생성 워터마크를 넣습니다. 꺼도 기관 설정에 따라 들어갈 수 있습니다."),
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
                      timeout_minutes: int = 15, first_frame=None, reference_images=None,
                      watermark: bool = False) -> IO.NodeOutput:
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
            # 본문은 노드 입력과 설정만으로 정해집니다. 모델 조건 조회가 성공했는지에 따라 본문이 바뀌면
            # 다시 실행할 때 앞 접수를 찾지 못하기 때문입니다. 모델 조건은 아래 검사에만 씁니다.
            def encode_all(images) -> list[bytes]:
                return [encode_png(img, config.max_image_bytes) for img in tensor_to_pils(images)]

            # PNG 최적화는 오래 걸릴 수 있어 이벤트 루프 밖에서 합니다
            first_png, ref_png = await asyncio.gather(asyncio.to_thread(encode_all, first_frame),
                                                      asyncio.to_thread(encode_all, reference_images))
            if first_png:
                ratio_value = None  # 첫 장면 이미지의 비율을 따릅니다
            body = build_body(model, prompt, duration=duration, resolution=resolution, ratio=ratio_value, seed=seed,
                              first_frame=to_data_uri(first_png[0]) if first_png else None,
                              references=[to_data_uri(b) for b in ref_png], watermark=watermark)
            # 같은 요청의 열린 기록이 있으면 이미 접수된 작업이므로 지금의 모델 조건으로 막지 않습니다
            if find_previous(client, body, config.config_dir) is None:
                capability = None
                if config.public_console:
                    check_public_selection(model, resolution, config.extra_models)
                elif config.mode != "event" and model not in video_menu(False, config.extra_models)[0]:
                    raise SeoulRouteError("model_not_allowed")
                if config.mode == "event":
                    try:
                        catalog = await client.video_models()
                    except SeoulRouteError as err:
                        raise SeoulRouteError(err.code, status=err.status, detail=text("catalog_not_submitted")) from err
                    if not catalog:
                        raise SeoulRouteError("configuration_pending", detail=text("catalog_not_submitted"))
                    capability = next((m for m in catalog if m["id"] == model), None)
                    if capability is None:
                        raise SeoulRouteError("model_not_allowed")
                validate(model, duration=duration, resolution=resolution, ratio=ratio_value,
                         first_frame=len(first_png), references=len(ref_png),
                         image_bytes=[len(b) for b in first_png + ref_png], capability=capability)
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


class SeoulRouteAccount(IO.ComfyNode):
    @classmethod
    def define_schema(cls) -> IO.Schema:
        return IO.Schema(
            node_id="SeoulRoute_Account",
            display_name="SeoulRoute Usage & Models",
            category=CATEGORY,
            description=(
                "Connect info to Preview as Text. Shows event limits and video models, or general models for console keys. Free. "
                "행사 키의 남은 한도와 영상 모델 또는 콘솔 키의 일반 모델 목록을 확인합니다. info를 Preview as Text에 연결하세요."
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
                lines.extend(describe_usage(await client.event_usage()))
                lines.extend(describe_model(m) for m in await client.video_models())
            else:
                models = await client.general_models()
                lines.append(text("usage_general_key"))
                lines.append("GET /v1/models: " + (", ".join(models) or "—"))
        out = "\n".join(lines).replace(config.api_key, "<redacted>")
        return IO.NodeOutput(out, ui={"text": (out,)})


class SeoulRouteExtension(ComfyExtension):
    @override
    async def get_node_list(self) -> list[type[IO.ComfyNode]]:
        return [SeoulRouteVideoGenerate, SeoulRouteVideoFetch, SeoulRouteAccount]


async def comfy_entrypoint() -> SeoulRouteExtension:
    return SeoulRouteExtension()
