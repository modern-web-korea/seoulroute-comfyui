# ComfyUI용 서울라우트 노드

서울라우트 API 키 하나로 ComfyUI에서 동영상을 만듭니다. 로컬 GPU나 모델 내려받기가 필요 없습니다. 영상은 서울라우트 API가 만들고, 결과는 일반 `VIDEO` 출력으로 돌아옵니다. 그래서 **Save Video** 같은 기존 동영상 노드에 그대로 연결할 수 있습니다.

[English](README.md)

## 노드

| 노드 | 하는 일 |
|---|---|
| **SeoulRoute Video** | 텍스트로 영상 만들기(t2v), 첫 장면 이미지로 만들기(i2v, `first_frame`), 참고 이미지로 만들기(r2v, `reference_images`). 접수하고 기다린 뒤 결과를 받아 `video`·`job_id`·`info`로 내보냅니다 |
| **SeoulRoute Video (Fetch)** | 이미 접수된 작업의 결과를 `job_id`로 받습니다. 새 작업을 만들지 않습니다 |
| **SeoulRoute Usage & Models** | 행사 키로는 남은 한도와 영상 모델·설정을, 콘솔 키로는 일반 모델 목록을 보여 줍니다. 조회는 무료입니다. |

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

- **SeoulRoute Video는 입력이 새로울 때마다 유료 작업을 하나 만듭니다.** 프롬프트·이미지·seed·설정 가운데 하나라도 바꾸면 새 입력입니다. `seed`의 기본 동작은 `fixed`입니다. `randomize`로 바꾸면 큐에 넣을 때마다 새 유료 작업이 생깁니다.
- 입력을 **바꾸지 않고** 다시 실행하면 두 번 청구되지 않습니다. 노드는 `ComfyUI/user/seoulroute/jobs.jsonl`에 기록을 남깁니다(요청 해시만 남기고 프롬프트와 이미지는 남기지 않음). 같은 입력의 앞 실행이 7일 안에 끝났다면 그 결과를 다시 받습니다. 도중에 멈췄다면(시간 초과, 실행 중단, 연결 끊김, 재시작) 같은 작업을 이어 받거나, 24시간 안이면 같은 멱등 키(idempotency key)로 다시 보냅니다. 같은 프롬프트로 **새** 영상을 받으려면 seed를 바꿉니다.
- 기록 파일에 쓰지 못하면 접수하지 않습니다. 연결이 끊겼을 때 같은 작업을 이어 받을 수 없기 때문입니다.
- `job_id`를 **SeoulRoute Video (Fetch)**에 넣어도 다시 비용을 내지 않고 결과를 받습니다. 실행을 멈춰도 접수된 작업은 취소하지 않습니다.
- 결과는 서버에 7일 동안 보관합니다.
- `watermark`는 기본으로 꺼져 있습니다. 켜면 눈에 보이는 AI 워터마크를 넣습니다. 꺼도 기관 설정에 따라 들어갈 수 있습니다. 실제처럼 보이는 영상을 공개할 때는 AI로 만들었다는 표시를 직접 넣어야 할 수 있습니다.
- 요청은 설정한 API 주소로만 보내고 리다이렉트를 따라가지 않으므로 키가 다른 곳으로 가지 않습니다. 키는 로그·오류·노드 출력 어디에도 나오지 않습니다.

## 모델

콘솔 키를 쓰면 모델 목록에 공개 가격표의 영상 모델인 `happyhorse-1.1-t2v`가 나옵니다. 행사 키나 별도 API 주소를 쓰면 `happyhorse-1.1-i2v`와 `wan3.0-video`도 나옵니다. 이미지 예제를 실행하려면 i2v 모델 권한이 필요합니다. 키마다 쓸 수 있는 모델과 길이·해상도·비율·이미지 조건은 서버가 정합니다. 행사 키라면 **SeoulRoute Usage & Models**가 보여 줍니다. 다른 모델을 쓸 수 있다고 안내받으면 `config.json`의 `"models"`에 모델 ID를 더합니다.

콘솔 키로 조회한 일반 모델 목록만으로는 영상 사용 권한을 알 수 없습니다. 영상 권한과 허용 모델은 기관 관리자에게, 잔액과 사용액은 콘솔에서 확인하세요.

## 오류

오류는 한국어·영어 문구와 짧은 코드로 보여 줍니다.

| 코드 | 확인할 내용 |
|---|---|
| `limit_exceeded` | 이용 한도와 진행 중인 작업 수를 확인하세요. |
| `event_limit_exceeded` | 행사 키 한도에 도달했습니다. **SeoulRoute Usage & Models**에서 남은 한도를 확인하세요. |
| `insufficient_balance` | 잔액이 부족합니다. 운영진이나 기관 관리자에게 문의하세요. |
| `media_upstream_rejected` | 프롬프트나 설정이 거절되었습니다. 입력 조건을 확인하세요. |
| `media_intake_paused` | 새 접수가 일시 중지됐습니다. 이번 요청에는 비용이 들지 않습니다. |
| `wait_timeout` · `result_unavailable` | 작업 ID를 **SeoulRoute Video (Fetch)**에 넣어 결과를 이어 받으세요. |

## 개발

```bash
python -m unittest discover -s tests
```

시험은 가짜 API 서버로 돌아가며 ComfyUI나 키가 필요 없습니다.
계정 위젯은 Node.js 22.15 이상에서 `node --test tests/account.test.mjs`로 따로 시험합니다.

## 라이선스

[MIT](LICENSE) © 모던웹연구소(Modern Web Labs)
