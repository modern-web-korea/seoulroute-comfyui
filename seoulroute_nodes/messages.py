# 노드에 보일 고정 문구입니다. 서버 원문, 프롬프트, 키는 여기에 들어가지 않습니다.
# 문구는 SeoulRoute MCP(packages/mcp/src/messages.ts)의 문구를 ComfyUI 사용 환경에 맞게 옮긴 것입니다.

MESSAGES: dict[str, tuple[str, str]] = {
    # 설정
    "config_api_key_missing": (
        "API 키가 설정되지 않았습니다. SEOULROUTE_API_KEY 환경 변수나 ComfyUI/user/seoulroute/config.json의 api_key에 키를 넣고 ComfyUI를 다시 시작해 주세요.",
        "No API key is set. Put your key in the SEOULROUTE_API_KEY environment variable or in api_key of ComfyUI/user/seoulroute/config.json, then restart ComfyUI.",
    ),
    "config_api_key_invalid": (
        "API 키의 모양이 올바르지 않습니다. 포털에서 받은 행사 키(43자)나 콘솔에서 받은 API 키(sr_ 또는 kh_로 시작)를 앞뒤 공백 없이 넣어 주세요.",
        "The API key does not look valid. Paste the 43-character event key from the portal or a console API key (starts with sr_ or kh_) without extra spaces.",
    ),
    "config_api_url_missing": (
        "API 주소가 설정되지 않았습니다. 콘솔 API 키를 쓰려면 SEOULROUTE_API_URL이나 config.json의 api_url에 안내받은 주소(https://로 시작)를 넣어 주세요.",
        "No API address is set. To use a console API key, put the address you were given (starting with https://) in SEOULROUTE_API_URL or api_url in config.json.",
    ),
    "config_api_url_invalid": (
        "API 주소는 https:// 주소여야 하고 경로·쿼리를 붙일 수 없습니다(같은 컴퓨터의 시험 주소만 http 허용).",
        "The API address must be an https:// address with no path or query (plain http is allowed only for this computer).",
    ),
    "config_file_invalid": (
        "ComfyUI/user/seoulroute/config.json을 읽지 못했습니다. JSON 형식인지 확인해 주세요.",
        "Could not read ComfyUI/user/seoulroute/config.json. Check that it is valid JSON.",
    ),
    # 서버 응답
    "unauthenticated": (
        "API 키 인증에 실패했습니다. 사용 중인 API 키의 상태를 확인해 주세요.",
        "API key authentication failed. Check the status of the API key you are using.",
    ),
    "forbidden": (
        "요청한 모델이나 작업을 실행할 권한이 없습니다. 모델 이름과 작업 내용을 확인해 주세요.",
        "You do not have permission to run the requested model or job. Check the model name and the job details.",
    ),
    "media_not_for_sale": (
        "이 모델과 조건은 아직 판매 가격이 없어 만들 수 없습니다. 비용은 나가지 않았습니다.",
        "This model and setting has no price yet, so it cannot be created. Nothing was charged.",
    ),
    "media_model_unavailable": (
        "이 모델은 지금 닫혀 있습니다. 다른 모델을 골라 주세요. 비용은 나가지 않았습니다.",
        "This model is closed right now. Pick another model. Nothing was charged.",
    ),
    "limit_exceeded": (
        "한도에 걸려 접수하지 않았습니다. 월 한도, 키 한도, 동시에 진행 중인 작업 수, 잔액 가운데 하나입니다. 진행 중인 작업과 잔액을 확인해 주세요.",
        "Not accepted because a limit was reached: the monthly limit, the key limit, the number of jobs running at once, or the balance. Check running jobs and your balance.",
    ),
    "invalid_media_input": (
        "동영상 요청의 입력값이 모델 조건에 맞지 않습니다. 비용은 나가지 않았습니다. 길이·해상도·비율·이미지를 확인해 주세요.",
        "The video request does not meet the model conditions. Nothing was charged. Check duration, resolution, ratio and images.",
    ),
    "invalid_input": (
        "지금 쓸 수 없는 모델이거나 요청 단위가 상한을 넘었습니다. 비용은 나가지 않았습니다.",
        "The model cannot be used right now or the requested amount is over the limit. Nothing was charged.",
    ),
    "conflict": (
        "같은 요청이 아직 처리 중입니다. 입력을 바꾸지 말고 잠시 뒤 다시 실행하면 같은 멱등 키로 이어서 확인합니다.",
        "The same request is still being processed. Run again shortly without changing the inputs; the node reuses the same idempotency key.",
    ),
    "not_found": (
        "작업을 찾을 수 없거나 결과가 없습니다. 작업 ID를 확인해 주세요. 결과는 7일 동안만 보관합니다.",
        "The job or its result was not found. Check the job ID. Results are kept for 7 days.",
    ),
    "job_forbidden": (
        "작업을 찾을 수 없거나 이 API 키로 볼 수 없는 작업입니다. 작업 ID와 API 키를 확인해 주세요.",
        "The job was not found or cannot be viewed with this API key. Check the job ID and the API key.",
    ),
    "body_too_large": (
        "보낼 내용이 너무 큽니다. 이미지를 더 작게 줄여 주세요. 비용은 나가지 않았습니다.",
        "The request is too large. Use a smaller image. Nothing was charged.",
    ),
    "unsupported_media_type": (
        "보낼 수 없는 이미지 형식입니다. PNG·JPEG·WebP만 받습니다.",
        "This image type cannot be sent. Only PNG, JPEG and WebP are accepted.",
    ),
    "rate_limited": (
        "짧은 시간에 요청이 너무 많거나 한도가 거의 찼습니다. 잠시 뒤 다시 실행해 주세요.",
        "Too many requests in a short time, or the limit is nearly used up. Run again shortly.",
    ),
    "media_upstream_rejected": (
        "모델이 요청을 실행하지 않고 거절했습니다. 프롬프트나 설정을 바꿔 다시 실행해 주세요. 사용액은 운영진 확인 뒤 정리됩니다.",
        "The model rejected the request without running it. Change the prompt or settings and run again. Any usage is settled after operator review.",
    ),
    "media_intake_paused": (
        "점검이나 장애로 지금은 새 동영상 접수를 멈췄습니다. 비용은 나가지 않았습니다. 이미 접수한 작업은 Fetch 노드로 받을 수 있습니다.",
        "New video requests are paused for maintenance or an outage. Nothing was charged. Jobs already accepted can still be fetched with the Fetch node.",
    ),
    "media_unavailable": (
        "지금 동영상 생성을 받을 수 없습니다. 잠시 뒤 다시 실행하고 계속되면 운영자에게 알려 주세요.",
        "Video generation is not available right now. Try again later and contact the operator if it continues.",
    ),
    "server_error": (
        "서버에서 오류가 났습니다. 잠시 뒤 다시 실행하고 계속되면 운영자에게 알려 주세요.",
        "The server returned an error. Try again later and contact the operator if it continues.",
    ),
    "unexpected_response": (
        "서버 응답을 해석하지 못했습니다. API 주소가 맞는지 확인해 주세요.",
        "The server response could not be read. Check the API address.",
    ),
    "redirect_refused": (
        "서버가 다른 주소로 넘기려 해서 멈췄습니다. 키를 다른 곳으로 보내지 않기 위해 따라가지 않습니다. API 주소를 확인해 주세요.",
        "The server tried to redirect, so the request stopped. Redirects are not followed so the key is never sent elsewhere. Check the API address.",
    ),
    "network_error": (
        "서버에 연결하지 못했습니다. 인터넷 연결과 API 주소를 확인해 주세요.",
        "Could not reach the server. Check your connection and the API address.",
    ),
    "timeout": (
        "서버 응답이 늦어 기다리기를 멈췄습니다.",
        "The server took too long to respond.",
    ),
    "create_uncertain": (
        "접수 응답을 받지 못했습니다. 접수됐을 수도 있습니다. 입력을 바꾸지 말고 다시 실행하면 같은 멱등 키로 보내므로 새 작업이 생기지 않습니다. 입력을 바꾸면 새 유료 작업이 됩니다.",
        "No reply was received, so the job may have been accepted. Run again without changing the inputs: the node resends with the same idempotency key, so no new job is made. Changing the inputs creates a new paid job.",
    ),
    # 작업 상태
    "job_failed": (
        "동영상을 만들지 못했습니다. 사용액이 잡혔는지는 포털·콘솔에서 확인해 주세요.",
        "The video could not be made. Check the portal or console to see whether usage was recorded.",
    ),
    "job_outcome_unknown": (
        "작업 결과를 확인하지 못했습니다. 사용액이 잡혔을 수 있습니다. 운영자에게 작업 ID를 알려 주세요.",
        "The job outcome could not be confirmed and usage may have been recorded. Send the job ID to the operator.",
    ),
    "job_cancelled": (
        "취소된 작업이라 결과를 받을 수 없습니다.",
        "The job was cancelled, so there is no result.",
    ),
    "wait_timeout": (
        "정한 시간 안에 끝나지 않아 기다리기를 멈췄습니다. 작업은 계속 진행됩니다. 입력을 바꾸지 않고 다시 실행하거나 SeoulRoute Video (Fetch) 노드에 작업 ID를 넣으면 새 비용 없이 결과를 받습니다.",
        "The job did not finish in time, so waiting stopped. The job keeps running. Run again without changing the inputs, or put the job ID in the SeoulRoute Video (Fetch) node, to get the result at no extra cost.",
    ),
    "interrupted": (
        "실행을 멈췄습니다. 이미 접수된 작업은 취소되지 않았으니, 입력을 바꾸지 않고 다시 실행하거나 SeoulRoute Video (Fetch) 노드에 작업 ID를 넣어 결과를 받을 수 있습니다.",
        "The run was interrupted. A job that was already accepted is not cancelled; run again without changing the inputs, or put its job ID in the SeoulRoute Video (Fetch) node, to get the result.",
    ),
    "download_incomplete": (
        "결과 파일을 끝까지 받지 못했습니다. Fetch 노드로 다시 받아 주세요.",
        "The result file was not fully downloaded. Fetch it again with the Fetch node.",
    ),
    "download_failed": (
        "결과 파일을 저장하지 못했습니다(디스크 공간·권한 확인). 작업은 끝났으니 입력을 바꾸지 않고 다시 실행하거나 Fetch 노드로 다시 받아 주세요.",
        "The result file could not be saved (check disk space and permissions). The job is finished; run again without changing the inputs or fetch it with the Fetch node.",
    ),
    "job_log_unwritable": (
        "작업 기록 파일(ComfyUI/user/seoulroute/jobs.jsonl)에 쓰지 못해 접수하지 않았습니다. 기록이 없으면 연결이 끊겼을 때 같은 작업을 이어 받을 수 없기 때문입니다. 폴더 권한과 디스크 공간을 확인해 주세요.",
        "Not submitted because the job log (ComfyUI/user/seoulroute/jobs.jsonl) could not be written. Without it the node cannot resume the same job after a dropped connection. Check folder permissions and disk space.",
    ),
    "download_too_large": (
        "결과 파일이 너무 커서 받지 않았습니다.",
        "The result file is too large to download.",
    ),
    "no_result": (
        "작업은 끝났지만 결과 파일이 없습니다. 운영자에게 작업 ID를 알려 주세요.",
        "The job finished but has no result file. Send the job ID to the operator.",
    ),
    # 노드 입력 검사
    "invalid_job_id": (
        "작업 ID 모양이 올바르지 않습니다. vj_로 시작하는 값을 그대로 넣어 주세요.",
        "The job ID is not valid. Use the value starting with vj_ exactly as given.",
    ),
    "prompt_required": (
        "프롬프트를 입력해 주세요.",
        "Enter a prompt.",
    ),
    "image_conflicting": (
        "first_frame과 reference_images는 함께 쓸 수 없습니다. 첫 장면 이미지 하나이면 first_frame, 참고 이미지 여러 장이면 reference_images를 연결해 주세요.",
        "Connect either first_frame (one first-frame image) or reference_images (reference images), not both.",
    ),
    "image_too_large": (
        "이미지를 허용 크기 안으로 줄이지 못했습니다. 더 작은 이미지를 연결해 주세요.",
        "The image could not be reduced below the allowed size. Connect a smaller image.",
    ),
    "first_frame_batch": (
        "first_frame에는 이미지 한 장만 연결해 주세요. 여러 장이면 reference_images를 쓰거나 한 장을 골라 주세요.",
        "Connect exactly one image to first_frame. For several images use reference_images, or pick one image.",
    ),
    "too_many_images": (
        "참고 이미지가 너무 많습니다. 모델이 받는 장수 안으로 줄여 주세요.",
        "Too many reference images. Reduce them to the number the model accepts.",
    ),
    "model_mismatch": (
        "모델과 입력이 맞지 않습니다. t2v는 이미지 없이, i2v는 first_frame, r2v는 reference_images를 연결해 주세요.",
        "The model and inputs do not match. Use t2v without images, i2v with first_frame and r2v with reference_images.",
    ),
    "usage_general_key": (
        "콘솔 API 키로는 잔액을 조회할 수 없습니다. 잔액과 사용액은 콘솔에서 확인해 주세요.",
        "Balance cannot be read with a console API key. Check balance and usage in the console.",
    ),
}


def text(code: str) -> str:
    ko, en = MESSAGES.get(code, MESSAGES["server_error"])
    return f"{ko}\n{en}"
