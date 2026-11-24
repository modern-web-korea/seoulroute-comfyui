# ComfyUI용 서울라우트 노드

서울라우트 API 키 하나로 ComfyUI에서 동영상을 만듭니다. 로컬 GPU나 모델 내려받기가 필요 없습니다. 영상은 서울라우트 API가 만들고, 결과는 일반 `VIDEO` 출력으로 돌아옵니다. 그래서 **Save Video** 같은 기존 동영상 노드에 그대로 연결할 수 있습니다.

[English](README.md)

## 노드

| 노드 | 하는 일 |
|---|---|
| **SeoulRoute Video** | 텍스트로 영상 만들기(t2v), 첫 장면 이미지로 만들기(i2v, `first_frame`), 참고 이미지로 만들기(r2v, `reference_images`). 접수하고 기다린 뒤 결과를 받아 `video`·`job_id`·`info`로 내보냅니다 |
| **SeoulRoute Video (Fetch)** | 이미 접수된 작업의 결과를 `job_id`로 받습니다. 새 작업을 만들지 않습니다 |
| **SeoulRoute Usage & Models** | 남은 한도(행사 키)와 이 키로 쓸 수 있는 모델·설정을 보여 줍니다. 비용이 들지 않습니다 |

예제 워크플로우는 [`example_workflows/`](example_workflows)에 있고 ComfyUI 템플릿 목록에도 나옵니다.

## 설치

- **ComfyUI-Manager**: `SeoulRoute`를 검색합니다(Comfy Registry 게시 뒤부터).
- **직접 설치**: 이 저장소를 `ComfyUI/custom_nodes/`에 내려받고 ComfyUI를 다시 시작합니다. 추가로 설치할 파이썬 패키지는 없습니다.

ComfyUI 0.31.0 이상이 필요합니다.

## API 키 설정

키는 노드에 입력하지 않습니다. 노드 값은 워크플로우 파일과 PNG 메타데이터에 저장되므로, 위젯에 넣은 키는 이미지나 워크플로우를 공유하는 순간 함께 퍼집니다.

아래 둘 중 하나로 설정하고 ComfyUI를 다시 시작합니다.

1. 환경 변수

   ```bash
   export SEOULROUTE_API_KEY="발급받은 키"
   ```

2. 설정 파일 `ComfyUI/user/seoulroute/config.json`

   ```json
   { "api_key": "발급받은 키" }
   ```

둘 다 있으면 환경 변수를 씁니다.

키는 두 종류를 받습니다.

- **행사 키**(43자, 행사 포털에서 발급): `https://gateway.seoulroute.ai`에 자동으로 연결합니다.
- **콘솔 API 키**(`sr_`로 시작): 안내받은 API 주소도 `SEOULROUTE_API_URL`이나 `config.json`의 `"api_url"`에 넣어야 합니다.

`config.json`의 선택 항목은 다음과 같습니다.

| 키 | 뜻 |
|---|---|
| `api_url` | API 주소(`https://`만 허용, 로컬 시험용 `http://127.0.0.1`은 허용) |
| `models` | 모델 목록에 더할 모델 ID. 예: `["model-id"]` |
| `max_image_mb` | 보내는 이미지 한 장의 최대 크기(1~20, 기본 10). 큰 이미지는 줄여서 보냅니다 |

## 비용과 안전

- **SeoulRoute Video를 실행할 때마다 유료 작업이 하나 생깁니다.** 입력을 바꾸지 않고 같은 그래프를 다시 큐에 넣으면 ComfyUI 캐시를 써서 API를 다시 부르지 않습니다. 이 때문에 `seed`의 기본 동작을 `fixed`로 두었습니다. `randomize`로 바꾸면 큐에 넣을 때마다 새 유료 작업이 생깁니다.
- 접수 요청에는 늘 멱등 키(idempotency key)를 붙입니다. 접수 중에 연결이 끊기면 같은 키로 다시 보내므로, 서버는 두 번째 작업을 만들지 않고 처음 작업을 돌려줍니다.
- 기다리기가 멈춰도(시간 초과, 실행 중단, ComfyUI 재시작) 작업은 **취소되지 않습니다**. `job_id`를 **SeoulRoute Video (Fetch)**에 넣으면 다시 비용을 내지 않고 결과를 받습니다. 작업 ID는 `ComfyUI/user/seoulroute/jobs.jsonl`에도 남습니다(프롬프트와 이미지는 남기지 않음).
- 결과는 서버에 7일 동안 보관합니다.
- 요청은 설정한 API 주소로만 보내고 리다이렉트를 따라가지 않으므로 키가 다른 곳으로 가지 않습니다. 키는 로그·오류·노드 출력 어디에도 나오지 않습니다.

## 오류

오류는 한국어·영어 문구와 짧은 코드로 보여 줍니다. 예를 들어 `limit_exceeded`(한도나 잔액 부족), `media_upstream_rejected`(모델이 프롬프트나 설정을 거절), `media_intake_paused`(점검 중이며 비용 없음), `wait_timeout`(Fetch 노드로 이어 받기)이 있습니다.

## 개발

```bash
python -m unittest discover -s tests
```

시험은 가짜 API 서버로 돌아가며 ComfyUI나 키가 필요 없습니다.

## 라이선스

[MIT](LICENSE) © 모던웹연구소(Modern Web Labs)
