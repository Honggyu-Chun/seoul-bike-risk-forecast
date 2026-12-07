# 개발 환경의 모델 API 실행 스크립트

배포 서버가 SSH 터널로 호출하는 실시간 모델 API(`python -m cycleon.live_api.host`, 포트 18101)를 개발 환경에서 띄우는 스크립트입니다. 경로는 연구실 데스크탑 기준입니다.

| 파일 | 역할 |
|---|---|
| `serve.vbs` | 예약 작업 `CycleOn-Final-Weather-API-18101`이 부팅·로그온 때 창 없이 실행 |
| `serve.ps1` | 감독 반복문. Python이 종료되면 10초 뒤 다시 실행합니다. 120초 안에 죽으면 60초 뒤에 실행합니다. 이전 로그는 `logs/serve_*.log`로 보존합니다 |
| `health_check.js` | 상태 파일과 공개 `/api/status`를 확인해 `health/latest.json`·`health/history.jsonl`에 기록합니다. 키·토큰은 읽지 않습니다 |

## 제어 (관리자 권한 불필요)
- 재시작: 작업 폴더 `runtime/`에 `RESTART_REQUESTED` 빈 파일을 만듭니다. 서비스 중이면 매시 40~52분에, 서비스 중이 아니면 바로 종료되고 감독 반복문이 새 코드로 다시 띄웁니다.
- 완전 정지: `runtime/STOP_SERVICE`와 `runtime/RESTART_REQUESTED`를 함께 만듭니다.

## 스스로 복구하는 경우
- `state.json` 교체가 잠깐 막히면 약 7.5초 동안 재시도합니다.
- 오류를 보고하는 중에 또 오류가 나도 수집 반복문은 계속 돕니다.
- 수집 스레드가 죽었거나 600초 동안 정상 tick이 없으면 감시 스레드가 종료 코드 3으로 종료하고, 감독 반복문이 다시 띄웁니다.
