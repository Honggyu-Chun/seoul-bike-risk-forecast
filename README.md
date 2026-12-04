# CycleOn

**이용할 정각에 따릉이가 남아 있을 확률과 걸어갈 거리를 함께 보고 대여소를 고르는 서비스입니다.**

![암사역 반경 500m 안의 추천 대여소 세 곳과 현재 재고·가용 확률·거리](assets/cycleon-recommendation.png)

- **실제 조회** · 2026년 12월 4일 13:18, 연구실 PC에서 암사역의 14시 이용을 조회했습니다. 1순위는 암사역 3번 출구로, 당시 재고 25대·직선거리 98m였습니다.
- **확률 읽기** · 1순위의 모델 추정값은 99.9902%입니다. 화면은 정수로 반올림해 100%로 표시합니다. [검색과 대여소 상세 화면](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Results-and-Usage)

## 언제 쓰나요?

- 17시 40분에 퇴근길을 계획하면서 19시에 탈 자전거를 찾습니다. 지금 가까운 곳에 2대가 있어도 이용할 때까지 남아 있을지는 알기 어렵습니다.
- **2시간 뒤**를 선택하면 기준 정각인 17시에서 두 시간 뒤인 19시를 조회합니다. 지도에서 현재 재고와 19시의 가용 확률을 함께 보고, 조금 더 걸을지 결정할 수 있습니다.

## 어떻게 연결되나요?

![브라우저, 앱 서버, 연구실 모델 API와 외부 공공 API의 연결 구조](assets/system-architecture.png)

<sub>**그림 1.** 시스템 구조. 실선은 조회할 때의 요청·응답, 점선은 주기 수집입니다. 번호는 추천 한 건이 처리되는 순서입니다.</sub>

- **웹**에서 장소·목표 시각·반경을 고르면 **앱 백엔드**가 기준 정각을 확인하고 SSH 터널로 **연구실 모델 API**에 추천을 요청합니다(①→②). 모델 API는 정각마다 미리 계산한 확률로 후보를 정렬해 돌려줍니다(③).
- **모델**은 재고 이력·주변 대여소·기준 시각 이전에 발표된 예보로 목표 정각의 0대 확률 r을 계산합니다. 화면은 **1 − r**을 가용 확률로 보여 주고, 추천은 **r + 0.05 × 거리/반경**이 작은 순서입니다. [전체 구조와 추론 경로](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Architecture)

## 추천이 실제로 나아졌나요?

![고정 요청 190,080건에서 목표 정각 0대 대여소 추천 비율이 6.73%에서 2.78%로 감소](assets/recommendation-replay.png)

<sub>**그림 2.** 2025년 하반기 과거 재생, 반경 500m 고정 요청 190,080건의 결과 구성. 두 방식 모두 188,049건을 추천하고 2,031건을 보류했습니다.</sub>

- **빈 대여소를 7,520건 덜 추천했습니다.** 현재 자전거가 있는 가장 가까운 곳을 고르는 방식은 목표 정각에 0대인 곳을 12,800건 추천했고, CycleOn은 5,280건이었습니다(**58.75% 감소**). 그 대가로 평균 직선거리가 **78.08m** 늘었습니다.
- 이 결과는 과거 자료에서 **C 대체 모델과 예측 보류 경로**를 재생해 집계했습니다. 현장 대여 성공과 2026년 웹 시연은 각각 별도로 확인할 사항입니다. [추천 평가의 분모와 한계](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Evaluation)

## 1·2·3시간 예측은 어떻게 달라졌나요?

![예측 간격별 네 방법의 F1과 61일 일별 F1 차이](assets/horizon-f1.png)

<sub>**그림 3.** 2025년 5~6월 개발 평가. (a) 같은 유효 관측에서 계산한 간격별 F1. (b) 날짜별 F1 차이(모델 − 현재 재고 유지), 점 하나가 하루입니다. *(b)의 1시간은 기준선과 같은 기준일 집계가 있는 P51입니다.</sub>

- **현재 재고 유지** 대비 세 간격 평균 F1이 67.09%에서 71.03%로 높아졌습니다(**+3.94%p**). 간격이 길수록 차이가 커져 3시간에는 +5.96%p였습니다. 61일 중 개선한 날은 1시간 55일(P51 기준), 2시간 57일, 3시간 58일입니다.
- 1시간에는 P53, 2시간에는 P51, 3시간에는 P48을 사용합니다. 입력·학습 방식 비교, 신규 고갈 탐지와 오경보, 특징 중요도를 함께 기록했습니다. [실험 그래프와 모델 선택 근거](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Development) · [확률 검증과 공식 목표 결과](https://github.com/Honggyu-Chun/seoul-bike-risk-forecast/wiki/Evaluation)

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
- **그림 다시 그리기** · 모든 그래프와 도식은 `assets/src`의 matplotlib 코드로 만들었습니다. `python assets/src/plots.py`는 함께 올린 집계 CSV에서, `python assets/src/diagrams.py`는 코드에서 확인한 구성으로 그립니다.
