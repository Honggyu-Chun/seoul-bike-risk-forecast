# CycleOn

**이용할 정각에 따릉이가 남아 있을 확률과 걸어갈 거리를 함께 보고 대여소를 고르는 서비스입니다.**

![암사역 반경 500m 안의 추천 대여소 세 곳과 현재 재고·가용 확률·거리](assets/cycleon-recommendation.png)

- **실제 조회** · 2026년 12월 4일 13:18, 연구실 PC에서 암사역의 14시 이용을 조회했습니다. 1순위는 암사역 3번 출구로, 당시 재고 25대·직선거리 98m였습니다.
- **확률 읽기** · 1순위의 모델 추정값은 99.9902%입니다. 화면은 정수로 반올림해 100%로 표시합니다. [검색과 대여소 상세 화면](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Results-and-Usage)

## 언제 쓰나요?

- 17시 40분에 퇴근길을 계획하면서 19시에 탈 자전거를 찾습니다. 지금 가까운 곳에 2대가 있어도 이용할 때까지 남아 있을지는 알기 어렵습니다.
- **2시간 뒤**를 선택하면 기준 정각인 17시에서 두 시간 뒤인 19시를 조회합니다. 지도에서 현재 재고와 19시의 가용 확률을 함께 보고, 조금 더 걸을지 결정할 수 있습니다.

## 어떻게 연결되나요?

![브라우저에서 앱 백엔드와 연구실 모델로 이어지는 전체 시스템과 앱 재고 DB·기상 입력](assets/system-architecture.png)

- **웹**에서 장소·목표 시각·반경을 고르면 **앱 백엔드**가 기준 정각을 확인하고 **연구실 모델 API**에 추천을 요청합니다.
- **모델**은 대여소별 재고 이력·주변 대여소·목표 시각 예보로 0대 확률을 계산합니다. 화면은 이를 **1대 이상 있을 확률**로 표시합니다. 추천 순위에는 고갈 위험과 직선거리를 함께 씁니다. [전체 구조와 데이터 출처](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Architecture)

## 추천이 실제로 나아졌나요?

![동일하게 188,049건을 추천하면서 목표 정각 0대 추천은 12,800건에서 5,280건으로 감소](assets/recommendation-replay.png)

- **빈 대여소를 7,520건 덜 추천했습니다.** 2025년 하반기 반경 500m의 고정 요청 190,080건에서 두 방식 모두 188,049건을 추천했습니다. 현재 자전거가 있는 가장 가까운 곳을 고르는 방식 대비 **58.75% 감소**했고, 평균 추가 직선거리는 **78.08m**였습니다.
- 이 결과는 과거 자료에서 **C 대체 모델과 예측 보류 경로**를 재생해 집계했습니다. 현장 대여 성공과 2026년 웹 시연은 각각 별도로 확인할 사항입니다. [추천 평가의 분모와 한계](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Evaluation)

## 1·2·3시간 예측은 어떻게 달라졌나요?

![현재 수량 유지 대비 1시간 F1 1.72%p, 2시간 4.13%p, 3시간 5.96%p 개선](assets/horizon-f1.png)

- **2025년 5~6월 개발 평가**에서 현재 재고 유지 대비 세 간격 평균 F1이 67.09%에서 71.03%로 높아졌습니다(**+3.94%p**). 1시간에는 P53, 2시간에는 P51, 3시간에는 P48을 사용했습니다.
- 입력·학습 방식 8종의 비교, 네 후보의 61일 F1 분포, 신규 고갈 탐지와 오경보를 함께 기록했습니다. [실험 그래프와 모델 선택 근거](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Development) · [확률 검증과 공식 목표 결과](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Evaluation)

## 사용과 실행

1. 현재 위치 또는 검색한 장소를 선택합니다.
2. 기준 정각에서 1·2·3시간 뒤 중 이용할 시각과 탐색 반경을 고릅니다.
3. 추천 카드에서 거리·재고·확률을 비교하고 대여소를 눌러 상세 예측을 확인합니다.

저장소를 내려받은 후 Python 3.12 가상환경의 `모델개발` 폴더에서 실행합니다.

~~~bash
python -m pip install -r requirements-team-model.txt
python -m team_model demo
~~~

- **모델 데모**는 예제 재고·예보로 실제 저장 모델을 호출합니다. [첫 예측 빠른 시작](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/blob/main/모델개발/docs/cycleon/FINAL_MODEL_QUICKSTART.md)
- **웹 실행과 검증**은 별도 앱 백엔드와 재고 DB를 사용합니다. [백엔드 실행](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/blob/main/backend/README.md) · [서울 10곳 통합 QA](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Web-Integration) · [Wiki 홈](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki)
