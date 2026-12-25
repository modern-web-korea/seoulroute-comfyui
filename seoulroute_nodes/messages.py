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
    "payload_missing": (
        "서버에서 입력 파일을 찾지 못해 영상 생성을 시작하지 않았습니다. 비용은 발생하지 않았습니다. 다시 실행해 주세요.",
        "The server could not find the input file. Generation did not start and you were not charged. Run again.",
    ),
    "storage_failed": (
        "서버에서 파일을 처리하지 못했습니다. 먼저 작업 ID로 운영자에게 문의하세요. 새 유료 작업을 만들려면 SeoulRoute Video에서 seed를 바꾸세요.",
        "The server could not process the file. Contact support with the job ID first. To start a new paid job, change the seed in SeoulRoute Video.",
    ),
    "result_expired": (
        "결과를 받을 수 있는 기간이 지났습니다. 새 유료 작업을 만들려면 SeoulRoute Video에서 seed를 바꾸세요.",
        "The result has expired. To start a new paid job, change the seed in SeoulRoute Video.",
    ),
    "upstream_rejected": (
        "생성 서비스에서 요청을 거절했습니다. 입력 조건을 확인하고 문제가 계속되면 작업 ID를 운영자에게 알려 주세요.",
        "The service rejected the request. Check the inputs. If the issue persists, give the job ID to support.",
    ),
    "retry_limit": (
        "같은 입력의 재시도 한도에 도달했습니다. 새 작업을 만들기 전에 사용 내역을 확인하세요.",
        "Retry limit reached. Check usage before creating a new job.",
    ),
    "request_mismatch": (
        "앞선 작업과 요청 내용이 다릅니다. 다시 접수하지 않았습니다. 기존 작업 ID와 사용 내역을 확인하세요.",
        "The request differs from the previous job. Nothing was resubmitted. Check the previous job ID and usage.",
    ),
    "queue_cancelled": (
        "대기 중 작업이 취소됐습니다. 행사 운영진에게 작업 ID를 알려 주세요.",
        "The queued job was cancelled. Give the job ID to the organizer.",
    ),
    "queue_cancelled_by_operator": (
        "운영자가 대기열을 비워 작업이 취소됐습니다. 비용은 발생하지 않았습니다. 잠시 후 다시 실행하세요.",
        "An operator cleared the queue. This job was not charged. Try again later.",
    ),
    "upstream_busy": (
        "대기 시간 안에 영상 생성이 시작되지 않았습니다. 잠시 후 다시 실행하세요.",
        "Video generation could not start within the queue deadline. Try again later.",
    ),
    "media_queue_full": (
        "동영상 대기열이 가득 차 접수하지 않았습니다. 비용은 발생하지 않았습니다. 잠시 후 다시 실행하세요.",
        "The video queue is full. No job was accepted or charged. Try again later.",
    ),
    "event_limit_exceeded": (
        "행사 키의 한도에 도달했습니다. SeoulRoute Usage & Models에서 남은 한도를 확인하고 운영진에게 문의하세요.",
        "Event key limit reached. Check Usage & Models and contact the organizer.",
    ),
    "insufficient_balance": (
        "잔액이 부족합니다. 행사 운영진이나 기관 관리자에게 잔액을 확인해 주세요.",
        "Insufficient balance. Contact the organizer or organization administrator.",
    ),
    "model_not_allowed": (
        "이 키로 쓸 수 없는 모델입니다. 행사 키는 SeoulRoute Usage & Models에서 영상 모델을 확인하세요. 콘솔 키는 관리자에게 권한을 확인하세요.",
        "This model is unavailable for this key. Check Usage & Models for event keys or ask your administrator for console keys.",
    ),
    "event_key_inactive": (
        "행사 키가 활성 상태가 아닙니다. 포털에서 수령 상태를 확인하고 운영진에게 문의하세요.",
        "This event key is inactive. Check the portal or contact the organizer.",
    ),
    "event_not_started": (
        "행사 시작 후 다시 실행하세요.",
        "Run again after the event starts.",
    ),
    "event_closed": (
        "행사가 끝났습니다. 운영진에게 다음 이용 일정을 확인하세요.",
        "The event has ended. Ask the organizer about access.",
    ),
    "event_key_on_hold": (
        "행사 키 사용이 보류되었습니다. 운영진에게 문의하세요. 이미 접수된 작업은 보류가 풀린 뒤 같은 입력으로 이어 받으세요.",
        "This event key is on hold. Contact the organizer. Once the hold is lifted, resume any accepted job with the same inputs.",
    ),
    "event_on_hold": (
        "행사가 일시 보류되었습니다. 운영진에게 문의하세요. 이미 접수된 작업은 행사 재개 후 같은 입력으로 이어 받으세요.",
        "The event is on hold. Contact the organizer. When the event resumes, use the same inputs to resume any accepted job.",
    ),
    "organization_suspended": (
        "기관의 서비스 이용이 정지되었습니다. 기관 관리자에게 문의하세요.",
        "Service has been suspended for this organization. Contact your organization administrator.",
    ),
    "catalog_not_submitted": (
        "행사 모델 목록을 확인할 수 없어 새 작업을 접수하지 않았습니다.",
        "No new job was submitted because the event model list was unavailable.",
    ),
    "configuration_pending": (
        "행사 모델 설정을 준비 중입니다. 잠시 뒤 다시 실행하세요.",
        "The event model settings are being prepared. Try again shortly.",
    ),
    "general_models_unavailable": (
        "일반 모델 목록을 볼 수 없습니다. API 주소와 일반 모델 조회 권한을 기관 관리자에게 확인하세요.",
        "The general model list is unavailable. Ask your administrator to check the API address and access to the list.",
    ),
    "unauthenticated": (
        "API 키 인증에 실패했습니다. 행사 키는 포털에서, 콘솔 키는 콘솔에서 상태를 확인하세요. 키와 API 주소가 같은 환경인지 확인한 뒤 ComfyUI를 다시 시작하세요.",
        "Authentication failed. Check the key in the portal or console, match the API address to its environment, then restart ComfyUI.",
    ),
    "forbidden": (
        "이 키에 영상 사용 권한이 없을 수 있습니다. 기관 관리자에게 키의 영상 권한과 허용 모델을 확인해 주세요.",
        "Ask the organization administrator to check video access and allowed models for this key.",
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
        "이용 한도에 도달해 접수하지 않았습니다. 월 한도, 키나 행사의 한도, 진행 중인 작업 수를 확인하세요.",
        "The job was not accepted. Check the monthly limit, key or event limits and the number of jobs running at once.",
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
        "작업을 찾을 수 없거나 결과가 없습니다. 작업 ID와 결과 만료 여부를 확인하세요. 새로 만들면 비용이 들 수 있습니다.",
        "The job or its result was not found. Check the job ID and whether the result expired. A new generation may incur a charge.",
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
        "생성 서비스가 요청을 거절했습니다. 입력 조건을 확인하세요. 사용액은 운영진 확인 뒤 정리됩니다.",
        "The service rejected the request. Check the input requirements. Any usage is settled after operator review.",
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
        "작업 결과를 확인하지 못했습니다. 사용액이 잡혔을 수 있으니 운영자에게 작업 ID를 알려 주세요. 새 유료 작업을 만들려면 SeoulRoute Video에서 seed를 바꾸세요.",
        "The job outcome is unknown and usage may have been recorded. Contact support with the job ID. To start a new paid job, change the seed in SeoulRoute Video.",
    ),
    "job_cancelled": (
        "취소된 작업이라 결과를 받을 수 없습니다. 새 유료 작업을 만들려면 SeoulRoute Video에서 seed를 바꾸세요.",
        "The job was cancelled, so there is no result. To start a new paid job, change the seed in SeoulRoute Video.",
    ),
    "wait_timeout": (
        "정한 시간 안에 끝나지 않아 기다리기를 멈췄습니다. 작업은 계속 진행됩니다. 입력을 바꾸지 않고 다시 실행하거나 SeoulRoute Video (Fetch) 노드에 작업 ID를 넣으면 새 비용 없이 결과를 받습니다.",
        "The job did not finish in time, so waiting stopped. The job keeps running. Run again without changing the inputs, or put the job ID in the SeoulRoute Video (Fetch) node, to get the result at no extra cost.",
    ),
    "interrupted": (
        "실행을 멈췄습니다. 이미 접수된 작업은 취소되지 않았으니, 입력을 바꾸지 않고 다시 실행하거나 SeoulRoute Video (Fetch) 노드에 작업 ID를 넣어 결과를 받을 수 있습니다.",
        "The run was interrupted. A job that was already accepted is not cancelled; run again without changing the inputs, or put its job ID in the SeoulRoute Video (Fetch) node, to get the result.",
    ),
    "result_unavailable": (
        "영상은 완성됐지만 결과를 받지 못했습니다. 새로 만들지 말고 아래 작업 ID로 SeoulRoute Video (Fetch)를 실행하세요. 계속 실패하면 운영자에게 문의하세요.",
        "The video is ready but could not be downloaded. Use SeoulRoute Video (Fetch) with the job ID below. Contact support if it keeps failing.",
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
    "video_not_listed": (
        "공개 가격표의 영상 조건을 확인하세요. 기본값은 happyhorse-1.1-t2v, 720P 또는 1080P입니다. 기존 작업은 Fetch로 받을 수 있습니다.",
        "Check the public video prices. Choose happyhorse-1.1-t2v at 720P or 1080P. Use Fetch for an existing job.",
    ),
    "model_mismatch": (
        "모델과 입력이 맞지 않습니다. t2v는 이미지 없이, i2v는 first_frame, r2v는 reference_images를 연결해 주세요.",
        "The model and inputs do not match. Use t2v without images, i2v with first_frame and r2v with reference_images.",
    ),
    "usage_general_key": (
        "일반 모델 목록입니다. 동영상 권한과 허용 모델은 기관 관리자에게, 잔액과 사용액은 콘솔에서 확인하세요.",
        "This general model list does not confirm video access. Ask your administrator about video models and check usage in the console.",
    ),
}


def text(code: str) -> str:
    ko, en = MESSAGES.get(code, MESSAGES["server_error"])
    return f"{ko}\n{en}"
