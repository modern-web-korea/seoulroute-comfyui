"""SeoulRoute API nodes for ComfyUI.

API 키는 SEOULROUTE_API_KEY 환경 변수나 ComfyUI/user/seoulroute/config.json에서 읽습니다.
"""

from .seoulroute_nodes.nodes import comfy_entrypoint

WEB_DIRECTORY = "./web"

__all__ = ["comfy_entrypoint", "WEB_DIRECTORY"]
