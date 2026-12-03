// =========================================================
// 설정: config.js 파일에서 환경 변수 및 API 키를 불러옵니다.
// (config.js가 없을 경우 기본값으로 동작)
// =========================================================
const USE_MOCK = typeof CONFIG !== "undefined" ? CONFIG.USE_MOCK : true;
const API_BASE_URL = typeof CONFIG !== "undefined" ? CONFIG.API_BASE_URL : "http://127.0.0.1:8100";
const SEOUL_BIKE_API_KEY = typeof CONFIG !== "undefined" ? CONFIG.SEOUL_BIKE_API_KEY : "";

// 계정 스크립트(script.js)와 공유하는 로컬 즐겨찾기 키 (비로그인/모의 모드 호환용)
const FAVORITES_STORAGE_KEY = "cycleon_favorites";

// 가천대학교 글로벌캠퍼스(성남) 기준 좌표 및 주소
const GACHON_GLOBAL_CAMPUS = {
  name: "가천대학교 글로벌캠퍼스",
  address: "경기도 성남시 수정구 성남대로 1342",
  latitude: 37.4507,
  longitude: 127.1288
};

// 카카오맵 인스턴스 및 마커 관리 객체
let searchKakaoMap = null;
let resultKakaoMap = null;
let searchMapOverlays = [];
let resultMapOverlays = [];
let cachedSeoulBikes = null;

// 사유 코드 한글 매핑
const REASON_MESSAGES = {
  station_unknown_or_ineligible: "예측 자료 부족 (대상 외 대여소)",
  station_identity_not_verified_for_model: "대여소 정보 확인 중 (예측 보류)",
  historical_model_code_unknown: "과거 학습 이력 없는 대여소",
  base_not_precomputed: "새 정각 데이터 준비 중 · 갱신 대기",
  base_inventory_unavailable: "기준 정각 재고 자료 없음",
  base_inventory_stale: "기준 정각 재고 갱신 지연",
  ai_unavailable: "AI 예측 서버 일시 연결 지연",
  no_station_within_radius: "선택한 반경 내에 대여소가 없습니다. 위에서 반경을 넓혀 다시 조회해 보세요.",
  no_fresh_positive_eligible_prediction: "현재 반경 내 조건을 충족하는 추천 대여소가 없습니다.",
  recommendation_policy_not_selected: "추천 정책이 보류된 상태입니다."
};

const DAY_TYPE_LABELS = {
  weekday: "평일",
  weekend: "주말",
  all: "전체"
};

function buildMockHourlyByDayType(baseHours) {
  return {
    all: {
      day_type: "all",
      days: 14,
      hours: baseHours.map((v, h) => ({ hour: h, avg_inventory: v, samples: 280 }))
    },
    weekday: {
      day_type: "weekday",
      days: 10,
      hours: baseHours.map((v, h) => ({
        hour: h,
        avg_inventory: Math.max(1, v + (h >= 7 && h <= 9 ? 2 : h >= 17 && h <= 19 ? -1 : 0)),
        samples: 200
      }))
    },
    weekend: {
      day_type: "weekend",
      days: 4,
      hours: baseHours.map((v, h) => ({
        hour: h,
        avg_inventory: Math.max(1, v + (h >= 13 && h <= 17 ? 3 : -1)),
        samples: 80
      }))
    }
  };
}

// 모의 데이터 (백엔드 Public Schema 구조 100% 동일 - 현재 중심 좌표 기준 동적 생성)
function createMockStations(
  centerLat = GACHON_GLOBAL_CAMPUS.latitude,
  centerLon = GACHON_GLOBAL_CAMPUS.longitude
) {
  const now = Date.now();
  const baseHour = new Date();
  baseHour.setMinutes(0, 0, 0);

  const t1 = new Date(baseHour.getTime() + 1 * 3600 * 1000).toISOString();
  const t2 = new Date(baseHour.getTime() + 2 * 3600 * 1000).toISOString();
  const t3 = new Date(baseHour.getTime() + 3 * 3600 * 1000).toISOString();

  const mockA = buildMockHourlyByDayType([10, 9, 8, 7, 6, 5, 7, 11, 9, 6, 5, 6, 8, 10, 8, 7, 5, 3, 4, 6, 8, 9, 10, 10]);
  const mockB = buildMockHourlyByDayType([7, 7, 6, 5, 5, 4, 6, 8, 7, 5, 4, 5, 6, 7, 5, 5, 4, 2, 3, 4, 6, 7, 7, 7]);
  const mockC = buildMockHourlyByDayType([6, 5, 5, 4, 4, 3, 5, 7, 6, 4, 3, 4, 5, 6, 3, 4, 3, 1, 2, 3, 5, 6, 6, 6]);

  return [
    {
      station_id: "ST-MOCK-1",
      name: "추천 대여소A",
      latitude: centerLat + 0.0022,
      longitude: centerLon - 0.0021,
      distance_m: 310,
      latest_inventory: 8,
      latest_inventory_received_at: new Date(now - 30 * 1000).toISOString(),
      inventory_fresh: true,
      predictions: [
        { target_at: t1, available_probability: 0.88, risk_probability: 0.12, is_risk: false, reason: null },
        { target_at: t2, available_probability: 0.72, risk_probability: 0.28, is_risk: false, reason: null },
        { target_at: t3, available_probability: 0.41, risk_probability: 0.59, is_risk: true, reason: null }
      ],
      hourly_avg_response: mockA.all,
      mock_hourly_by_type: mockA
    },
    {
      station_id: "ST-MOCK-2",
      name: "추천 대여소B",
      latitude: centerLat + 0.0028,
      longitude: centerLon + 0.0025,
      distance_m: 390,
      latest_inventory: 5,
      latest_inventory_received_at: new Date(now - 45 * 1000).toISOString(),
      inventory_fresh: true,
      predictions: [
        { target_at: t1, available_probability: 0.80, risk_probability: 0.20, is_risk: false, reason: null },
        { target_at: t2, available_probability: 0.65, risk_probability: 0.35, is_risk: false, reason: null },
        { target_at: t3, available_probability: 0.35, risk_probability: 0.65, is_risk: true, reason: null }
      ],
      hourly_avg_response: mockB.all,
      mock_hourly_by_type: mockB
    },
    {
      station_id: "ST-MOCK-3",
      name: "추천 대여소C",
      latitude: centerLat - 0.0025,
      longitude: centerLon + 0.0032,
      distance_m: 470,
      latest_inventory: 3,
      latest_inventory_received_at: new Date(now - 60 * 1000).toISOString(),
      inventory_fresh: true,
      predictions: [
        { target_at: t1, available_probability: 0.72, risk_probability: 0.28, is_risk: false, reason: null },
        { target_at: t2, available_probability: 0.50, risk_probability: 0.50, is_risk: true, reason: null },
        { target_at: t3, available_probability: null, risk_probability: null, is_risk: null, reason: "station_unknown_or_ineligible" }
      ],
      hourly_avg_response: mockC.all,
      mock_hourly_by_type: mockC
    }
  ];
}

// 모의 반경 내 일반 대여소 (지도 전체 대여소 표시용)
function createMockNearbyStations(
  centerLat = GACHON_GLOBAL_CAMPUS.latitude,
  centerLon = GACHON_GLOBAL_CAMPUS.longitude
) {
  const now = Date.now();
  return [
    ...createMockStations(centerLat, centerLon),
    {
      station_id: "ST-MOCK-4",
      name: "주변 대여소D",
      latitude: centerLat + 0.0014,
      longitude: centerLon - 0.0038,
      distance_m: 440,
      latest_inventory: 4,
      latest_inventory_received_at: new Date(now - 40 * 1000).toISOString(),
      inventory_fresh: true
    },
    {
      station_id: "ST-MOCK-5",
      name: "주변 대여소E",
      latitude: centerLat - 0.0034,
      longitude: centerLon - 0.0022,
      distance_m: 580,
      latest_inventory: 2,
      latest_inventory_received_at: new Date(now - 50 * 1000).toISOString(),
      inventory_fresh: true
    }
  ];
}

// 마이 리포트 모의 데이터
let mockReportState = {
  week: "2026-11-23",
  weeks: ["2026-11-23", "2026-11-16"],
  items: [
    {
      id: 101,
      station_id: "ST-MOCK-1",
      station_name: "추천 대여소A",
      target_at: new Date(Date.now() - 2 * 3600 * 1000).toISOString(),
      horizon_hours: 1,
      risk_probability: 0.12,
      is_risk: false,
      outcome: "hit",
      actual_inventory: 7,
      rented: true
    },
    {
      id: 102,
      station_id: "ST-MOCK-2",
      station_name: "추천 대여소B",
      target_at: new Date(Date.now() - 5 * 3600 * 1000).toISOString(),
      horizon_hours: 2,
      risk_probability: 0.20,
      is_risk: false,
      outcome: "miss",
      actual_inventory: 0,
      rented: false
    },
    {
      id: 103,
      station_id: "ST-MOCK-3",
      station_name: "추천 대여소C",
      target_at: new Date(Date.now() + 1 * 3600 * 1000).toISOString(),
      horizon_hours: 1,
      risk_probability: 0.28,
      is_risk: false,
      outcome: null,
      actual_inventory: null,
      rented: null
    }
  ]
};

let appState = {
  locationText: GACHON_GLOBAL_CAMPUS.name,
  lastGeocodedQuery: GACHON_GLOBAL_CAMPUS.name,
  currentAddress: `${GACHON_GLOBAL_CAMPUS.address} (${GACHON_GLOBAL_CAMPUS.name})`,
  latitude: GACHON_GLOBAL_CAMPUS.latitude, // 가천대학교 글로벌캠퍼스(성남) 좌표
  longitude: GACHON_GLOBAL_CAMPUS.longitude,
  horizonHours: 1,
  radiusM: 500,
  supportedTargets: [],
  recommendedList: [],
  nearbyStations: []
};

document.addEventListener("DOMContentLoaded", async () => {
  if (document.body.classList.contains("detail-page")) {
    await initDetailPage();
    return;
  }

  if (document.body.classList.contains("report-page")) {
    await initReportPage();
    return;
  }

  // 초기 화면 입력창을 '가천대학교 글로벌캠퍼스'로 동기화
  const locInput = document.getElementById("locationInput");
  if (locInput) {
    locInput.value = appState.locationText;
  }

  updateCurrentTimeBadge();
  initKakaoMaps();
  bindMainEvents();

  // 초기 화면 로드 시 '가천대학교 글로벌캠퍼스(성남)' 좌표 기준으로 지도 및 예시 대여소 핀 로드
  await refreshSearchMapPreview();

  if (!USE_MOCK) {
    await syncServerStatus();
  }
});

/* ==========================================
   좌표 -> 한글 주소 역지오코딩 (카카오 우선 + 무료 오픈API 백업)
========================================== */
async function reverseGeocodeCoords(lat, lon) {
  // 1. 카카오 Geocoder 시도
  if (typeof kakao !== "undefined" && kakao.maps && kakao.maps.services) {
    const kakaoAddr = await new Promise((resolve) => {
      try {
        const geocoder = new kakao.maps.services.Geocoder();
        geocoder.coord2Address(lon, lat, (result, status) => {
          if (status === kakao.maps.services.Status.OK && result && result[0]) {
            const road = result[0].road_address?.address_name;
            const jibun = result[0].address?.address_name;
            resolve(road || jibun || null);
          } else {
            resolve(null);
          }
        });
      } catch (e) {
        resolve(null);
      }
    });

    if (kakaoAddr) return kakaoAddr;
  }

  // 2. 카카오 실패 또는 file:// 실행 시 한국어 OpenStreetMap Nominatim 백업 호출
  try {
    const res = await fetch(
      `https://nominatim.openstreetmap.org/reverse?format=json&accept-language=ko&lat=${lat}&lon=${lon}`
    );
    const data = await res.json();
    if (data && data.address) {
      const a = data.address;
      const parts = [
        a.city || a.province,
        a.borough || a.city_district || a.county,
        a.quarter || a.suburb || a.neighbourhood || a.town || a.village,
        a.road,
        a.house_number
      ].filter(Boolean);

      if (parts.length > 0) {
        return parts.join(" ");
      }
    }
    if (data && data.display_name) {
      return data.display_name.split(",").reverse().slice(2).join(" ").trim();
    }
  } catch (e) {}

  return null;
}

/* ==========================================
   카카오맵 초기화 및 마커/후보지 렌더링
========================================== */
function initKakaoMaps() {
  if (typeof kakao === "undefined" || !kakao.maps) {
    console.warn("카카오맵 SDK가 로드되지 않았습니다. config.js의 KAKAO_MAP_APP_KEY와 도메인 등록을 확인하세요.");
    return;
  }

  const searchBox = document.getElementById("searchMapBox");
  const resultBox = document.getElementById("resultMapBox");
  const initialCenter = new kakao.maps.LatLng(appState.latitude, appState.longitude);

  if (searchBox) {
    searchBox.innerHTML = "";
    searchKakaoMap = new kakao.maps.Map(searchBox, {
      center: initialCenter,
      level: 4
    });
  }

  if (resultBox) {
    resultBox.innerHTML = "";
    resultKakaoMap = new kakao.maps.Map(resultBox, {
      center: initialCenter,
      level: 4
    });
  }

  if (appState.nearbyStations && appState.nearbyStations.length > 0) {
    updateKakaoMapMarkers(
      searchKakaoMap,
      searchMapOverlays,
      appState.nearbyStations.slice(0, 3),
      appState.nearbyStations
    );
  }
}

// 두 위경도 좌표 간 직선거리(m) 계산 (하버사인 공식)
function getDistanceMeters(lat1, lon1, lat2, lon2) {
  const R = 6371000;
  const dLat = ((lat2 - lat1) * Math.PI) / 180;
  const dLon = ((lon2 - lon1) * Math.PI) / 180;
  const a =
    Math.sin(dLat / 2) * Math.sin(dLat / 2) +
    Math.cos((lat1 * Math.PI) / 180) *
      Math.cos((lat2 * Math.PI) / 180) *
      Math.sin(dLon / 2) *
      Math.sin(dLon / 2);
  return R * 2 * Math.atan2(Math.sqrt(a), Math.sqrt(1 - a));
}

// 서울 열린데이터광장 실시간 따릉이 데이터 조회 (인증키 입력 시 실제 데이터 호출)
async function loadRealSeoulBikeStations(centerLat, centerLon, radiusM) {
  if (!SEOUL_BIKE_API_KEY) return null;

  try {
    if (!cachedSeoulBikes) {
      const [res1, res2, res3] = await Promise.all([
        fetch(`http://openapi.seoul.go.kr:8088/${SEOUL_BIKE_API_KEY}/json/bikeList/1/1000/`),
        fetch(`http://openapi.seoul.go.kr:8088/${SEOUL_BIKE_API_KEY}/json/bikeList/1001/2000/`),
        fetch(`http://openapi.seoul.go.kr:8088/${SEOUL_BIKE_API_KEY}/json/bikeList/2001/3000/`)
      ]);
      const [d1, d2, d3] = await Promise.all([res1.json(), res2.json(), res3.json()]);
      const rows = [
        ...(d1?.rentBikeStatus?.row || []),
        ...(d2?.rentBikeStatus?.row || []),
        ...(d3?.rentBikeStatus?.row || [])
      ];
      if (rows.length > 0) {
        cachedSeoulBikes = rows;
      }
    }

    if (!cachedSeoulBikes || cachedSeoulBikes.length === 0) return null;

    const nowIso = new Date().toISOString();
    const baseHour = new Date();
    baseHour.setMinutes(0, 0, 0);

    const nearby = cachedSeoulBikes
      .map((row) => {
        const lat = parseFloat(row.stationLatitude);
        const lon = parseFloat(row.stationLongitude);
        const dist = getDistanceMeters(centerLat, centerLon, lat, lon);
        const inv = parseInt(row.parkingBikeTotCnt, 10) || 0;
        const cleanName = String(row.stationName || "").replace(/^\d+\.\s*/, "");
        const mockAvg = buildMockHourlyByDayType([8, 7, 6, 5, 5, 6, 8, 9, 8, 6, 6, 7, 8, 9, 8, 7, 6, 5, 6, 7, 8, 8, 8, 8]);

        return {
          station_id: row.stationId,
          name: cleanName,
          latitude: lat,
          longitude: lon,
          distance_m: Math.round(dist),
          latest_inventory: inv,
          latest_inventory_received_at: nowIso,
          inventory_fresh: true,
          predictions: [1, 2, 3].map((h) => {
            const prob = Math.min(0.96, Math.max(0.15, (inv + 1) / 10));
            return {
              target_at: new Date(baseHour.getTime() + h * 3600 * 1000).toISOString(),
              available_probability: Number(prob.toFixed(2)),
              risk_probability: Number((1 - prob).toFixed(2)),
              is_risk: prob < 0.5,
              reason: null
            };
          }),
          hourly_avg_response: mockAvg.all,
          mock_hourly_by_type: mockAvg
        };
      })
      .filter((st) => st.distance_m <= radiusM)
      .sort((a, b) => a.distance_m - b.distance_m);

    return nearby;
  } catch (e) {
    console.warn("서울시 따릉이 API 호출 실패 (모의 후보지로 대체):", e);
    return null;
  }
}

// 카카오맵 위에 현재 위치 + 추천 대여소(1~3순위) + 주변 후보지 마커 그리기
function updateKakaoMapMarkers(mapInstance, overlayStore, recommendedList = [], nearbyStations = []) {
  if (!mapInstance || typeof kakao === "undefined" || !kakao.maps) return;

  // 기존 오버레이/원 초기화
  overlayStore.forEach((item) => item.setMap(null));
  overlayStore.length = 0;

  const centerCoords = new kakao.maps.LatLng(appState.latitude, appState.longitude);
  mapInstance.relayout();
  mapInstance.setCenter(centerCoords);

  // 반경 크기에 맞게 지도 줌 레벨 조정
  const zoomLevel = appState.radiusM <= 500 ? 4 : appState.radiusM <= 1000 ? 5 : 6;
  mapInstance.setLevel(zoomLevel);

  // 1. 탐색 반경 원 표시
  const radiusCircle = new kakao.maps.Circle({
    center: centerCoords,
    radius: appState.radiusM,
    strokeWeight: 2,
    strokeColor: "#2563eb",
    strokeOpacity: 0.45,
    strokeStyle: "dashed",
    fillColor: "#3b82f6",
    fillOpacity: 0.08
  });
  radiusCircle.setMap(mapInstance);
  overlayStore.push(radiusCircle);

  // 2. 현재(선택) 위치 파란색 점 마커 표시
  const myLocHtml = `
    <div style="display:flex; align-items:center; gap:5px; background:#ffffff; border:2px solid #2563eb; border-radius:999px; padding:4px 10px; box-shadow:0 2px 8px rgba(0,0,0,0.18); font-size:12px; font-weight:700; color:#1e3a8a; white-space:nowrap;">
      <span style="width:10px; height:10px; border-radius:50%; background:#2563eb; display:inline-block;"></span>
      현재 위치
    </div>
  `;
  const myLocOverlay = new kakao.maps.CustomOverlay({
    position: centerCoords,
    content: myLocHtml,
    yAnchor: 0.5,
    zIndex: 10
  });
  myLocOverlay.setMap(mapInstance);
  overlayStore.push(myLocOverlay);

  // 3. 반경 내 일반 주변 후보지 마커 표시
  const recIds = new Set(recommendedList.map((st) => st.station_id));
  const others = (nearbyStations || []).filter(
    (st) => !recIds.has(st.station_id) && typeof st.latitude === "number" && typeof st.longitude === "number"
  );

  others.slice(0, 20).forEach((st) => {
    const pos = new kakao.maps.LatLng(st.latitude, st.longitude);
    const invText =
      st.latest_inventory !== null && st.latest_inventory !== undefined
        ? `${st.latest_inventory}대`
        : "-";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.style.cssText = `
      background: rgba(255, 255, 255, 0.96);
      border: 1.5px solid #64748b;
      border-radius: 999px;
      padding: 4px 9px;
      font-size: 11px;
      font-weight: 600;
      color: #334155;
      box-shadow: 0 2px 6px rgba(15, 23, 42, 0.15);
      cursor: pointer;
      white-space: nowrap;
    `;
    btn.textContent = `${st.name || st.station_id} (${invText})`;
    btn.title = `${st.name || st.station_id} · 현재 ${invText} (클릭 시 상세 보기)`;
    btn.addEventListener("click", () => goToStationDetail(st));

    const overlay = new kakao.maps.CustomOverlay({
      position: pos,
      content: btn,
      yAnchor: 1.1,
      zIndex: 4
    });
    overlay.setMap(mapInstance);
    overlayStore.push(overlay);
  });

  // 4. 추천 1~3순위 대여소 강조 마커 표시
  recommendedList.slice(0, 3).forEach((st, idx) => {
    if (typeof st.latitude !== "number" || typeof st.longitude !== "number") return;
    const pos = new kakao.maps.LatLng(st.latitude, st.longitude);
    const badgeBg = idx === 0 ? "#16a34a" : "#475569";
    const borderCol = idx === 0 ? "#16a34a" : "#94a3b8";
    const invText =
      st.latest_inventory !== null && st.latest_inventory !== undefined
        ? ` · ${st.latest_inventory}대`
        : "";

    const pinBtn = document.createElement("button");
    pinBtn.type = "button";
    pinBtn.style.cssText = `
      display: inline-flex;
      align-items: center;
      gap: 6px;
      background: #ffffff;
      border: 2px solid ${borderCol};
      border-radius: 999px;
      padding: 4px 10px 4px 5px;
      font-size: 12px;
      font-weight: 700;
      color: #0f172a;
      box-shadow: 0 4px 10px rgba(15, 23, 42, 0.2);
      cursor: pointer;
      white-space: nowrap;
    `;
    pinBtn.innerHTML = `
      <span style="width:20px; height:20px; border-radius:50%; background:${badgeBg}; color:#fff; display:inline-flex; align-items:center; justify-content:center; font-size:11px;">${idx + 1}</span>
      <span>${st.name || st.station_id}${invText}</span>
    `;
    pinBtn.addEventListener("click", () => goToStationDetail(st));

    const overlay = new kakao.maps.CustomOverlay({
      position: pos,
      content: pinBtn,
      yAnchor: 1.2,
      zIndex: 8
    });
    overlay.setMap(mapInstance);
    overlayStore.push(overlay);
  });
}

// 검색 화면 지도에 주변 따릉이 후보지(서울 외 지역은 예시 데이터) 즉시 미리보기 로드
async function refreshSearchMapPreview() {
  const realNearby = await loadRealSeoulBikeStations(
    appState.latitude,
    appState.longitude,
    appState.radiusM
  );
  const candidates =
    realNearby && realNearby.length > 0
      ? realNearby
      : createMockNearbyStations(appState.latitude, appState.longitude).filter(
          (st) => st.distance_m <= appState.radiusM
        );

  appState.nearbyStations = candidates;
  updateKakaoMapMarkers(searchKakaoMap, searchMapOverlays, candidates.slice(0, 3), candidates);
}

// 카카오 장소/주소 검색으로 좌표 이동 (실패 시 무료 오픈API로 대체 검색)
function searchKakaoKeywordAndMove(keyword, isInitial = false) {
  return new Promise(async (resolve) => {
    const compact = keyword.replace(/\s+/g, "");
    // '가천대학교' 입력 시 인천 메디컬캠퍼스가 아닌 성남 글로벌캠퍼스 좌표로 정확히 연결
    if (compact === "가천대학교" || compact === "가천대학교글로벌캠퍼스") {
      appState.latitude = GACHON_GLOBAL_CAMPUS.latitude;
      appState.longitude = GACHON_GLOBAL_CAMPUS.longitude;
      appState.currentAddress = `${GACHON_GLOBAL_CAMPUS.address} (${GACHON_GLOBAL_CAMPUS.name})`;
      appState.lastGeocodedQuery = keyword;
      await refreshSearchMapPreview();
      resolve(true);
      return;
    }

    const fallbackSearch = async () => {
      try {
        const res = await fetch(
          `https://nominatim.openstreetmap.org/search?format=json&accept-language=ko&limit=1&countrycodes=kr&q=${encodeURIComponent(keyword)}`
        );
        const list = await res.json();
        if (Array.isArray(list) && list.length > 0) {
          appState.latitude = parseFloat(list[0].lat);
          appState.longitude = parseFloat(list[0].lon);
          appState.lastGeocodedQuery = keyword;
          await refreshSearchMapPreview();
          return true;
        }
      } catch (e) {}
      return false;
    };

    if (typeof kakao === "undefined" || !kakao.maps || !kakao.maps.services) {
      const ok = await fallbackSearch();
      if (!ok && !isInitial) {
        alert("입력하신 장소나 주소를 찾지 못했습니다.");
      }
      if (!ok) {
        if (isInitial) appState.lastGeocodedQuery = keyword;
        await refreshSearchMapPreview();
      }
      resolve(ok || isInitial);
      return;
    }

    const places = new kakao.maps.services.Places();
    places.keywordSearch(keyword, async (data, status) => {
      if (status === kakao.maps.services.Status.OK && data.length > 0) {
        const first = data[0];
        appState.latitude = parseFloat(first.y);
        appState.longitude = parseFloat(first.x);
        appState.lastGeocodedQuery = keyword;
        await refreshSearchMapPreview();
        resolve(true);
        return;
      }

      const geocoder = new kakao.maps.services.Geocoder();
      geocoder.addressSearch(keyword, async (addrData, addrStatus) => {
        if (addrStatus === kakao.maps.services.Status.OK && addrData.length > 0) {
          appState.latitude = parseFloat(addrData[0].y);
          appState.longitude = parseFloat(addrData[0].x);
          appState.lastGeocodedQuery = keyword;
          await refreshSearchMapPreview();
          resolve(true);
        } else {
          const ok = await fallbackSearch();
          if (!ok && !isInitial) {
            alert("입력하신 장소나 주소를 지도에서 찾지 못했습니다.");
          }
          if (!ok) {
            if (isInitial) appState.lastGeocodedQuery = keyword;
            await refreshSearchMapPreview();
          }
          resolve(ok || isInitial);
        }
      });
    });
  });
}

// 공통 fetch 래퍼 (세션 쿠키 cycleon_session 포함)
async function apiFetch(path, options = {}) {
  const headers = {
    ...(options.body ? { "Content-Type": "application/json" } : {}),
    ...(options.headers || {})
  };

  return fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
    credentials: "include"
  });
}

// GET /api/status 호출 -> 기준 정각(base_at) 및 supported_targets 동기화
async function syncServerStatus() {
  try {
    const res = await apiFetch("/api/status");
    if (!res.ok) return null;
    const data = await res.json();

    if (Array.isArray(data.supported_targets) && data.supported_targets.length > 0) {
      appState.supportedTargets = data.supported_targets;
    }

    const badge = document.getElementById("currentTimeBadge");
    if (badge && data.base_at) {
      const now = new Date();
      const hh = String(now.getHours()).padStart(2, "0");
      const mm = String(now.getMinutes()).padStart(2, "0");
      const baseHour = formatKstHourNumber(data.base_at, now.getHours());
      badge.textContent = `${hh}:${mm} (기준 ${String(baseHour).padStart(2, "0")}:00)`;
    }
    return data;
  } catch (e) {
    return null;
  }
}

function updateCurrentTimeBadge() {
  const badge = document.getElementById("currentTimeBadge");
  if (!badge) return;

  const now = new Date();
  const hh = String(now.getHours()).padStart(2, "0");
  const mm = String(now.getMinutes()).padStart(2, "0");
  badge.textContent = `${hh}:${mm} (기준 ${hh}:00)`;
}

function syncRadiusButtons(radiusValue) {
  appState.radiusM = Number(radiusValue);
  document.querySelectorAll(".radius-btn").forEach((btn) => {
    btn.classList.toggle("active", Number(btn.dataset.radius) === appState.radiusM);
  });
}

function bindMainEvents() {
  // 이용 예정 시간 선택 (1시간 / 2시간 / 3시간 뒤)
  document.querySelectorAll("#horizonGroup .time-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      document.querySelectorAll("#horizonGroup .time-btn").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      appState.horizonHours = Number(btn.dataset.horizon);
    });
  });

  // 메인 화면 반경 선택 -> 지도 원 및 후보지 즉시 갱신
  document.querySelectorAll("#searchRadiusGroup .radius-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      syncRadiusButtons(btn.dataset.radius);
      await refreshSearchMapPreview();
    });
  });

  // 추천 결과 화면 반경 선택 -> 즉시 재조회
  document.querySelectorAll("#resultRadiusGroup .radius-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      syncRadiusButtons(btn.dataset.radius);
      await fetchAndShowRecommendations();
    });
  });

  // 현재 위치 버튼 -> GPS 좌표 취득 + 이중 역지오코딩 주소 변환 + 지도 이동
  document.getElementById("currentLocBtn").addEventListener("click", () => {
    const input = document.getElementById("locationInput");
    if (!navigator.geolocation) {
      input.value = appState.locationText;
      alert("이 브라우저에서는 위치 기능을 지원하지 않습니다.");
      return;
    }

    input.value = "현재 위치 확인 중...";
    navigator.geolocation.getCurrentPosition(
      async (pos) => {
        appState.latitude = pos.coords.latitude;
        appState.longitude = pos.coords.longitude;

        // 1. 카카오 + Nominatim 이중 역지오코딩으로 실제 한글 주소 변환
        let resolvedAddr = await reverseGeocodeCoords(appState.latitude, appState.longitude);

        // 2. 백엔드 연결 모드일 경우 서버 역지오코딩 우선 확인
        if (!USE_MOCK) {
          try {
            const res = await apiFetch(
              `/api/places/reverse?lat=${appState.latitude}&lon=${appState.longitude}`
            );
            if (res.ok) {
              const addrData = await res.json();
              if (addrData.in_seoul === false) {
                alert("서울 안에서만 추천해요.");
              }
              const serverAddr = addrData.road_address || addrData.address;
              if (serverAddr) {
                resolvedAddr = serverAddr;
              }
            }
          } catch (e) {}
        }

        // 3. 주변 따릉이 후보지 및 지도 먼저 갱신
        await refreshSearchMapPreview();

        // 4. 역지오코딩이 모두 실패했을 경우 가장 가까운 대여소명 또는 좌표로 안전하게 표시
        if (!resolvedAddr) {
          const nearest = appState.nearbyStations && appState.nearbyStations[0];
          resolvedAddr = nearest
            ? `${nearest.name} 인근`
            : `위도 ${appState.latitude.toFixed(4)}, 경도 ${appState.longitude.toFixed(4)}`;
        }

        appState.currentAddress = resolvedAddr;
        appState.locationText = resolvedAddr;
        appState.lastGeocodedQuery = resolvedAddr;
        input.value = resolvedAddr;
      },
      () => {
        input.value = appState.locationText;
        alert("현재 위치를 가져올 수 없습니다.\nindex.html을 직접 열면 브라우저 보안상 위치 권한이 차단될 수 있으니, 로컬 서버(Live Server 또는 실행하기.bat)로 실행해 주세요.");
      }
    );
  });

  // 대여소 추천받기 버튼 (01_메인화면 -> 02_추천결과화면)
  document.getElementById("recommendBtn").addEventListener("click", async () => {
    const keyword = document.getElementById("locationInput").value.trim();
    if (!keyword) {
      alert("장소 또는 주소를 입력해주세요.");
      return;
    }
    appState.locationText = keyword;

    if (keyword !== appState.lastGeocodedQuery) {
      if (!USE_MOCK) {
        const ok = await resolvePlaceKeyword(keyword);
        if (!ok) return;
      } else {
        const ok = await searchKakaoKeywordAndMove(keyword, false);
        if (!ok) return;
      }
    }

    await fetchAndShowRecommendations();
  });

  // 다시 검색하기 버튼 (02_추천결과화면 -> 01_메인화면)
  document.getElementById("resetSearchBtn").addEventListener("click", async () => {
    document.getElementById("resultView").hidden = true;
    document.getElementById("searchView").hidden = false;
    hideBanner("statusBanner");
    await refreshSearchMapPreview();
  });
}

// GET /api/places?query= 장소·주소 검색 (places.py PlacesResponse 반영)
async function resolvePlaceKeyword(keyword) {
  try {
    const res = await apiFetch(`/api/places?query=${encodeURIComponent(keyword)}`);
    if (!res.ok) {
      alert("주소 검색에 실패했습니다. 잠시 후 다시 시도해 주세요.");
      return false;
    }
    const data = await res.json();

    if (data.outside_seoul) {
      alert("서울 안의 장소를 검색하세요.");
      return false;
    }

    const candidates = Array.isArray(data.items) ? data.items : [];
    if (candidates.length === 0) {
      alert("검색 결과를 찾을 수 없습니다. 서울 내 다른 장소명이나 주소로 다시 검색해주세요.");
      return false;
    }

    let chosen = candidates[0];
    if (candidates.length > 1) {
      const listText = candidates
        .map((c, i) => `${i + 1}. ${c.name} (${c.road_address || c.address})`)
        .join("\n");
      const pick = prompt(`검색된 서울 내 장소 중 번호를 선택하세요:\n\n${listText}`, "1");
      if (pick === null) return false;
      const pickIdx = Number(pick) - 1;
      if (pickIdx >= 0 && pickIdx < candidates.length) {
        chosen = candidates[pickIdx];
      }
    }

    appState.latitude = chosen.latitude;
    appState.longitude = chosen.longitude;
    appState.locationText = chosen.name;
    appState.lastGeocodedQuery = chosen.name;
    document.getElementById("locationInput").value = chosen.name;
    return true;
  } catch (e) {
    alert("주소 검색 서버에 연결하지 못했습니다. 다시 시도해 주세요.");
    return false;
  }
}

function formatKstHourNumber(isoString, fallbackHour) {
  if (!isoString) return fallbackHour;
  const kstHour = new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul",
    hour: "numeric",
    hour12: false
  }).format(new Date(isoString));
  return Number(kstHour.replace("시", ""));
}

function formatKstDateTime(isoString) {
  if (!isoString) return "-";
  return new Intl.DateTimeFormat("ko-KR", {
    timeZone: "Asia/Seoul",
    month: "long",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false
  }).format(new Date(isoString));
}

function getInventoryFreshnessInfo(item) {
  const receivedAt = item.latest_inventory_received_at;
  let ageSeconds = null;

  if (receivedAt) {
    const parsed = new Date(receivedAt).getTime();
    if (!Number.isNaN(parsed)) {
      ageSeconds = Math.max(0, Math.round((Date.now() - parsed) / 1000));
    }
  } else if (item.debug && typeof item.debug.latest_inventory_age_seconds === "number") {
    ageSeconds = Math.round(item.debug.latest_inventory_age_seconds);
  }

  const isStale =
    typeof item.inventory_fresh === "boolean"
      ? !item.inventory_fresh
      : (typeof ageSeconds === "number" && ageSeconds > 300);

  let label = "수신 시각 확인 중";
  if (receivedAt) {
    const timeText = new Intl.DateTimeFormat("ko-KR", {
      timeZone: "Asia/Seoul",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false
    }).format(new Date(receivedAt));

    if (typeof ageSeconds === "number") {
      const ageText = ageSeconds < 60 ? `${ageSeconds}초 전` : `${Math.floor(ageSeconds / 60)}분 전`;
      label = `${timeText} 수신 (${ageText})`;
    } else {
      label = `${timeText} 수신`;
    }
  }

  return { isStale, label };
}

function calcAvailableProb(item) {
  if (!item) return null;
  if (typeof item.available_probability === "number") return item.available_probability;
  if (typeof item.risk_probability === "number") return 1 - item.risk_probability;
  return null;
}

// 반경 내 전체 대여소 조회 (서울시 실시간 API 우선, 없으면 백엔드/모의 데이터)
async function fetchNearbyStations(lat, lon, radiusM, targetAt) {
  const realNearby = await loadRealSeoulBikeStations(lat, lon, radiusM);
  if (realNearby && realNearby.length > 0) {
    return realNearby;
  }

  if (USE_MOCK) {
    return createMockNearbyStations(lat, lon).filter((st) => st.distance_m <= radiusM);
  }

  const query = `lat=${encodeURIComponent(lat)}&lon=${encodeURIComponent(lon)}&target_at=${encodeURIComponent(targetAt)}&radius_m=${encodeURIComponent(radiusM)}`;
  try {
    let res = await apiFetch(`/api/stations/nearby?${query}`);
    if (res.status === 404) {
      res = await apiFetch(`/api/stations?${query}`);
    }
    if (!res.ok) {
      console.warn("주변 대여소 조회 실패:", res.status, await res.text());
      return [];
    }
    const data = await res.json();
    if (Array.isArray(data)) return data;
    if (Array.isArray(data.items)) return data.items;
    if (Array.isArray(data.stations)) return data.stations;
    return [];
  } catch (e) {
    return [];
  }
}

async function fetchAndShowRecommendations() {
  showBanner("statusBanner", "추천 대여소를 불러오는 중입니다...", false);

  try {
    let list = [];
    let abstained = false;
    let reason = null;
    let selectedTargetAt = null;

    if (USE_MOCK) {
      const realNearby = await loadRealSeoulBikeStations(
        appState.latitude,
        appState.longitude,
        appState.radiusM
      );
      const sourcePool =
        realNearby && realNearby.length > 0
          ? realNearby
          : createMockStations(appState.latitude, appState.longitude).filter(
              (st) => st.distance_m <= appState.radiusM
            );

      list = sourcePool.slice(0, 3).map((st) => {
        const pred = st.predictions[appState.horizonHours - 1];
        selectedTargetAt = pred.target_at;
        return {
          ...st,
          target_at: pred.target_at,
          available_probability: pred.available_probability,
          risk_probability: pred.risk_probability,
          is_risk: pred.is_risk,
          reason: pred.reason
        };
      });

      if (list.length === 0) {
        abstained = true;
        reason = "no_station_within_radius";
      }
      appState.nearbyStations =
        realNearby && realNearby.length > 0
          ? realNearby
          : await fetchNearbyStations(appState.latitude, appState.longitude, appState.radiusM);
    } else {
      if (appState.supportedTargets.length < appState.horizonHours) {
        await syncServerStatus();
      }
      selectedTargetAt = appState.supportedTargets[appState.horizonHours - 1];
      if (!selectedTargetAt) {
        const fallback = new Date();
        fallback.setMinutes(0, 0, 0);
        fallback.setHours(fallback.getHours() + appState.horizonHours);
        selectedTargetAt = fallback.toISOString();
      }

      const [response, nearbyList] = await Promise.all([
        apiFetch("/api/recommendations", {
          method: "POST",
          body: JSON.stringify({
            latitude: appState.latitude,
            longitude: appState.longitude,
            target_at: selectedTargetAt,
            radius_m: appState.radiusM
          })
        }),
        fetchNearbyStations(appState.latitude, appState.longitude, appState.radiusM, selectedTargetAt)
      ]);

      appState.nearbyStations = nearbyList;

      if (!response.ok) {
        let errCode = null;
        try {
          const errBody = await response.json();
          errCode = errBody?.error?.code;
        } catch (e) {}

        if (response.status === 409 && errCode === "target_not_supported") {
          await syncServerStatus();
          return await fetchAndShowRecommendations();
        }
        if (response.status === 503 && errCode === "ai_unavailable") {
          abstained = true;
          reason = "ai_unavailable";
        } else {
          throw new Error("서버 응답 오류");
        }
      } else {
        const data = await response.json();
        abstained = Boolean(data.abstained);
        reason = data.reason;
        selectedTargetAt = data.target_at || selectedTargetAt;

        if (data.recommended) {
          list.push({ ...data.recommended, target_at: selectedTargetAt });
        }
        if (Array.isArray(data.alternatives)) {
          list = list.concat(
            data.alternatives.slice(0, 2).map((alt) => ({ ...alt, target_at: selectedTargetAt }))
          );
        }
      }
    }

    appState.recommendedList = list;
    renderResultView(list, abstained, reason, appState.nearbyStations);
    hideBanner("statusBanner");
  } catch (err) {
    showBanner("statusBanner", "서버 연결에 실패했습니다. 잠시 후 다시 시도해 주세요.", true, fetchAndShowRecommendations);
  }
}

function renderResultView(list, abstained, reason, nearbyStations = []) {
  const totalNearbyCount = nearbyStations.length;
  const nearbySuffix = totalNearbyCount > 0 ? ` · 반경 내 대여소 ${totalNearbyCount}곳` : "";

  document.getElementById("selectedSummaryText").textContent =
    `선택 위치: ${appState.locationText} · 이용 예정: ${appState.horizonHours}시간 뒤 · 반경: ${appState.radiusM.toLocaleString()}m${nearbySuffix}`;
  document.getElementById("currentAddressText").textContent =
    `현재 위치: ${appState.currentAddress}`;

  const container = document.getElementById("recommendCardsContainer");
  container.innerHTML = "";

  if (abstained || list.length === 0) {
    const msg =
      REASON_MESSAGES[reason] ||
      "현재 선택한 위치 주변에 추천할 수 있는 대여소가 없습니다.";
    container.innerHTML = `<div class="empty-rec-box">${msg}</div>`;
  } else {
    list.slice(0, 3).forEach((st, idx) => {
      const availProb = calcAvailableProb(st);
      const probText =
        availProb !== null ? `${Math.round(availProb * 100)}%` : "자료 부족";
      const probSubText =
        availProb === null && st.reason
          ? (REASON_MESSAGES[st.reason] || "예측 보류")
          : `${appState.horizonHours}시간 뒤 정각 기준`;

      const invText =
        st.latest_inventory !== null && st.latest_inventory !== undefined
          ? `${st.latest_inventory}대`
          : "알 수 없음";
      const freshInfo = getInventoryFreshnessInfo(st);
      const staleNote = freshInfo.isStale ? "5분 경과 재고" : freshInfo.label;

      const distText =
        typeof st.distance_m === "number" ? `${Math.round(st.distance_m)}m` : "-";

      const card = document.createElement("article");
      card.className = `rec-card ${idx === 0 ? "rank-first" : ""}`;
      card.innerHTML = `
        <span class="rec-rank-label">추천 ${idx + 1}순위</span>
        <h2 class="rec-station-title">${st.name || st.station_id}</h2>
        <div class="rec-divider"></div>
        <div class="rec-metrics-grid">
          <div>
            <span class="metric-label">현재 자전거 수</span>
            <span class="metric-value">${invText}</span>
            <span class="metric-sub ${freshInfo.isStale ? "warn" : ""}">${staleNote}</span>
          </div>
          <div>
            <span class="metric-label">1대 이상 확률</span>
            <span class="metric-value">${probText}</span>
            <span class="metric-sub">${probSubText}</span>
          </div>
          <div>
            <span class="metric-label">직선거리</span>
            <span class="metric-value">${distText}</span>
          </div>
        </div>
      `;

      card.addEventListener("click", () => goToStationDetail(st));
      container.appendChild(card);
    });
  }

  document.getElementById("searchView").hidden = true;
  document.getElementById("resultView").hidden = false;

  // resultView가 화면에 표시된 직후 카카오맵 레이아웃 재계산 및 마커 표시
  updateKakaoMapMarkers(resultKakaoMap, resultMapOverlays, list, nearbyStations);
}

function goToStationDetail(station) {
  sessionStorage.setItem("selectedStationDetail", JSON.stringify(station));
  window.location.href = "station-detail.html";
}

/* ==========================================
   03_[추가]대여소상세 초기화
========================================== */
function renderHourlyAverageChart(chartEl, hourlyAvgData, nowHour) {
  const fallbackMock = createMockStations()[0].hourly_avg_response;
  const resolvedAvg = hourlyAvgData || fallbackMock;
  const allHours = Array.isArray(resolvedAvg.hours) ? resolvedAvg.hours : fallbackMock.hours;

  const startHour = (nowHour - 1 + 24) % 24;
  const visibleHours = Array.from({ length: 5 }, (_, offset) => {
    const targetH = (startHour + offset) % 24;
    const found = allHours.find((item) => item.hour === targetH);
    return {
      hourLabel: `${targetH}시`,
      count: found && typeof found.avg_inventory === "number" ? found.avg_inventory : 0,
      hasData: found && typeof found.avg_inventory === "number"
    };
  });

  const maxVal = Math.max(...visibleHours.map((d) => d.count), 10);
  chartEl.innerHTML = visibleHours
    .map((d) => {
      const heightPx = d.hasData ? Math.max(16, Math.round((d.count / maxVal) * 160)) : 8;
      const valLabel = d.hasData ? `${d.count}대` : "-";
      return `
        <div class="bar-item">
          <span class="bar-val">${valLabel}</span>
          <div class="bar-fill" style="height: ${heightPx}px; ${d.hasData ? "" : "opacity:0.3;"}"></div>
          <span class="bar-hour">${d.hourLabel}</span>
        </div>
      `;
    })
    .join("");

  const rightCard = chartEl.closest(".detail-card");
  if (rightCard && resolvedAvg.days) {
    let avgNote = rightCard.querySelector(".avg-period-note");
    if (!avgNote) {
      avgNote = document.createElement("p");
      avgNote.className = "detail-footnote avg-period-note";
      rightCard.appendChild(avgNote);
    }
    const dayLabel = DAY_TYPE_LABELS[resolvedAvg.day_type] || "전체";
    avgNote.textContent = `※ 최근 ${resolvedAvg.days}일(${dayLabel}) 실측 수집분 기준 시간대별 평균 수량입니다.`;
  }
}

async function initDetailPage() {
  const saved = sessionStorage.getItem("selectedStationDetail");
  const station = saved ? JSON.parse(saved) : createMockStations()[0];

  document.getElementById("detailStationName").textContent = station.name || station.station_id;

  // 상세 페이지 카카오맵 초기화 및 대여소 마커·길찾기 링크 표시
  const detailMapEl = document.getElementById("detailMapBox");
  if (
    detailMapEl &&
    typeof kakao !== "undefined" &&
    kakao.maps &&
    typeof station.latitude === "number" &&
    typeof station.longitude === "number"
  ) {
    const stPos = new kakao.maps.LatLng(station.latitude, station.longitude);
    const detailMap = new kakao.maps.Map(detailMapEl, {
      center: stPos,
      level: 3
    });

    new kakao.maps.Marker({
      position: stPos,
      map: detailMap
    });

    const stName = encodeURIComponent(station.name || "따릉이 대여소");
    const kakaoNaviUrl = `https://map.kakao.com/link/to/${stName},${station.latitude},${station.longitude}`;

    const infoOverlay = new kakao.maps.CustomOverlay({
      position: stPos,
      yAnchor: 2.3,
      content: `
        <div style="background:#fff; border:1.5px solid #16a34a; border-radius:8px; padding:6px 10px; font-size:12px; font-weight:700; box-shadow:0 2px 6px rgba(0,0,0,0.15); display:flex; align-items:center; gap:8px;">
          <span>${station.name || station.station_id}</span>
          <a href="${kakaoNaviUrl}" target="_blank" rel="noopener" style="background:#16a34a; color:#fff; padding:2px 7px; border-radius:4px; text-decoration:none; font-size:11px;">길찾기</a>
        </div>
      `
    });
    infoOverlay.setMap(detailMap);
  }

  let predictionItems = Array.isArray(station.predictions) ? station.predictions : [];
  let latestInv = station.latest_inventory;
  let receivedAt = station.latest_inventory_received_at;
  let inventoryFresh = station.inventory_fresh;
  let hourlyAvgData = station.hourly_avg_response || null;

  if (!USE_MOCK && station.station_id) {
    try {
      const [predRes, avgRes] = await Promise.all([
        apiFetch("/api/predictions", {
          method: "POST",
          body: JSON.stringify({
            station_ids: [station.station_id],
            all_targets: true
          })
        }),
        apiFetch(`/api/stations/${encodeURIComponent(station.station_id)}/hourly-average?day_type=all`)
      ]);

      if (!predRes.ok) throw new Error("상세 예측 조회 실패");

      const predData = await predRes.json();
      if (Array.isArray(predData.items) && predData.items.length > 0) {
        predictionItems = [...predData.items].sort(
          (a, b) => new Date(a.target_at).getTime() - new Date(b.target_at).getTime()
        );
        latestInv = predictionItems[0].latest_inventory;
        receivedAt = predictionItems[0].latest_inventory_received_at;
        inventoryFresh = predictionItems[0].inventory_fresh;
      }

      if (avgRes.ok) {
        hourlyAvgData = await avgRes.json();
      }

      const viewTargetAt = station.target_at || predictionItems[0]?.target_at;
      if (viewTargetAt) {
        apiFetch("/api/me/views", {
          method: "POST",
          body: JSON.stringify({
            station_id: station.station_id,
            target_at: viewTargetAt
          })
        }).catch(() => {});
      }
    } catch (err) {
      showBanner("detailBanner", "상세 예측 정보를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", true, initDetailPage);
    }
  }

  const freshInfo = getInventoryFreshnessInfo({
    latest_inventory_received_at: receivedAt,
    inventory_fresh: inventoryFresh
  });

  const invLabel =
    latestInv !== null && latestInv !== undefined
      ? `현재 실측 자전거 ${latestInv}대`
      : "현재 수량 알 수 없음";
  document.getElementById("detailStationMeta").textContent =
    `${invLabel} · ${freshInfo.label}`;

  const staleEl = document.getElementById("detailStaleWarning");
  if (staleEl) {
    staleEl.hidden = !freshInfo.isStale;
  }

  const listEl = document.getElementById("hourlyPredictionList");
  listEl.innerHTML = "";

  const nowHour = new Date().getHours();
  [0, 1, 2].forEach((idx) => {
    const h = idx + 1;
    const pred = predictionItems[idx] || (idx === 0 ? station : {});
    const targetHour = formatKstHourNumber(pred.target_at, (nowHour + h) % 24);
    const avail = calcAvailableProb(pred);

    const probDesc =
      avail !== null
        ? `${targetHour}시 정각에 자전거가 1대 이상 있을 확률 ${Math.round(avail * 100)}%`
        : REASON_MESSAGES[pred.reason] || "예측 자료 부족";

    let badgeText = "보류";
    let badgeClass = "";
    if (avail !== null) {
      if (pred.is_risk === true) {
        badgeText = "위험 높음";
        badgeClass = "danger";
      } else {
        badgeText = "여유";
        badgeClass = "safe";
      }
    }

    const row = document.createElement("div");
    row.className = "hourly-row";
    row.innerHTML = `
      <div class="hourly-left">
        <strong>${h}시간 뒤 (${targetHour}시 정각)</strong>
        <span>${probDesc}</span>
      </div>
      <div class="risk-badge ${badgeClass}">${badgeText}</div>
    `;
    listEl.appendChild(row);
  });

  const chartEl = document.getElementById("avgChartArea");
  const rightCard = chartEl.closest(".detail-card");
  if (rightCard && !rightCard.querySelector(".day-type-tabs")) {
    const tabBar = document.createElement("div");
    tabBar.className = "day-type-tabs";
    tabBar.style.cssText = "display:flex; gap:6px; margin:8px 0 12px;";
    const initialType = (hourlyAvgData && hourlyAvgData.day_type) || "all";

    [
      { key: "all", label: "전체" },
      { key: "weekday", label: "평일" },
      { key: "weekend", label: "주말" }
    ].forEach((tab) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.dataset.dayType = tab.key;
      btn.textContent = tab.label;
      const isActive = tab.key === initialType;
      btn.style.cssText = `
        padding: 4px 12px;
        border-radius: 999px;
        border: 1px solid ${isActive ? "#16a34a" : "#cbd5e1"};
        background: ${isActive ? "#16a34a" : "#ffffff"};
        color: ${isActive ? "#ffffff" : "#475569"};
        font-size: 0.8rem;
        font-weight: 600;
        cursor: pointer;
      `;
      btn.addEventListener("click", async () => {
        tabBar.querySelectorAll("button").forEach((b) => {
          const active = b.dataset.dayType === tab.key;
          b.style.borderColor = active ? "#16a34a" : "#cbd5e1";
          b.style.background = active ? "#16a34a" : "#ffffff";
          b.style.color = active ? "#ffffff" : "#475569";
        });

        if (USE_MOCK) {
          const mockByType = station.mock_hourly_by_type || createMockStations()[0].mock_hourly_by_type;
          renderHourlyAverageChart(chartEl, mockByType[tab.key], nowHour);
          return;
        }

        try {
          const res = await apiFetch(
            `/api/stations/${encodeURIComponent(station.station_id)}/hourly-average?day_type=${tab.key}`
          );
          if (res.ok) {
            const nextAvg = await res.json();
            renderHourlyAverageChart(chartEl, nextAvg, nowHour);
          }
        } catch (e) {}
      });
      tabBar.appendChild(btn);
    });

    rightCard.insertBefore(tabBar, chartEl);
  }

  renderHourlyAverageChart(chartEl, hourlyAvgData, nowHour);

  const favBtn = document.getElementById("addFavoriteDetailBtn");
  const isAlreadySaved = getSavedFavorites().some((item) => item.station_id === station.station_id);
  if (isAlreadySaved) {
    favBtn.textContent = "즐겨찾기 저장됨";
  }

  favBtn.addEventListener("click", async () => {
    if (!USE_MOCK) {
      try {
        const res = await apiFetch("/api/me/favorites", {
          method: "POST",
          body: JSON.stringify({ station_id: station.station_id })
        });
        if (res.ok) {
          saveLocalFavorite(station);
          favBtn.textContent = "즐겨찾기 저장됨";
          alert(`'${station.name || station.station_id}' 대여소가 내 즐겨찾기에 추가되었습니다.`);
          return;
        }
      } catch (e) {}
    }

    const savedList = getSavedFavorites();
    if (savedList.some((item) => item.station_id === station.station_id)) {
      alert("이미 즐겨찾기에 추가된 대여소입니다.");
      return;
    }
    saveLocalFavorite(station);
    favBtn.textContent = "즐겨찾기 저장됨";
    alert(`'${station.name || station.station_id}' 대여소가 즐겨찾기에 추가되었습니다.`);
  });

  document.getElementById("backToListBtn").addEventListener("click", () => {
    window.location.href = "index.html";
  });
}

/* ==========================================
   04_마이 리포트 초기화 (GET /api/me/report, PATCH·DELETE /api/me/views)
========================================== */
async function initReportPage() {
  const weekSelect = document.getElementById("reportWeekSelect");
  const clearAllBtn = document.getElementById("clearAllViewsBtn");

  if (weekSelect) {
    weekSelect.addEventListener("change", async (e) => {
      await loadAndRenderReport(e.target.value);
    });
  }

  if (clearAllBtn) {
    clearAllBtn.addEventListener("click", async () => {
      if (!confirm("모든 예측 확인 기록을 삭제하시겠습니까?")) return;

      if (USE_MOCK) {
        mockReportState.items = [];
        await loadAndRenderReport(weekSelect?.value);
        return;
      }

      try {
        const res = await apiFetch("/api/me/views", { method: "DELETE" });
        if (res.ok || res.status === 204) {
          await loadAndRenderReport(weekSelect?.value);
        }
      } catch (e) {
        showBanner("reportBanner", "기록 삭제 중 오류가 발생했습니다.", true);
      }
    });
  }

  await loadAndRenderReport();
}

async function loadAndRenderReport(selectedWeek = null) {
  hideBanner("reportBanner");

  let reportData = null;

  if (USE_MOCK) {
    const items = mockReportState.items;
    const judgedItems = items.filter((it) => it.outcome === "hit" || it.outcome === "miss");
    const hitItems = items.filter((it) => it.outcome === "hit");
    const rentedItems = items.filter((it) => it.rented === true);

    reportData = {
      week: selectedWeek || mockReportState.week,
      weeks: mockReportState.weeks,
      summary: {
        viewed: items.length,
        judged: judgedItems.length,
        hits: hitItems.length,
        rented: rentedItems.length
      },
      items
    };
  } else {
    try {
      const query = selectedWeek ? `?week=${encodeURIComponent(selectedWeek)}` : "";
      const res = await apiFetch(`/api/me/report${query}`);

      if (res.status === 401) {
        showBanner("reportBanner", "로그인 후 마이 리포트를 확인할 수 있습니다. 상단 메뉴에서 로그인해 주세요.", false);
        renderReportView({
          week: "",
          weeks: [],
          summary: { viewed: 0, judged: 0, hits: 0, rented: 0 },
          items: []
        });
        return;
      }

      if (!res.ok) throw new Error("리포트 조회 실패");
      reportData = await res.json();
    } catch (e) {
      showBanner("reportBanner", "마이 리포트를 불러오지 못했습니다. 잠시 후 다시 시도해 주세요.", true, () =>
        loadAndRenderReport(selectedWeek)
      );
      return;
    }
  }

  renderReportView(reportData);
}

function renderReportView(data) {
  const weekSelect = document.getElementById("reportWeekSelect");
  if (weekSelect && Array.isArray(data.weeks)) {
    weekSelect.innerHTML = data.weeks
      .map((w, idx) => {
        const label = idx === 0 ? `${w} 주간 (최신)` : `${w} 주간`;
        const selected = String(w) === String(data.week) ? "selected" : "";
        return `<option value="${w}" ${selected}>${label}</option>`;
      })
      .join("");
  }

  const summary = data.summary || { viewed: 0, judged: 0, hits: 0, rented: 0 };
  document.getElementById("statViewed").textContent = `${summary.viewed}건`;

  const accuracyText =
    summary.judged > 0 ? `${Math.round((summary.hits / summary.judged) * 100)}%` : "—";
  document.getElementById("statAccuracy").textContent = accuracyText;
  document.getElementById("statJudgedDetail").textContent =
    `적중 ${summary.hits}건 / 판정 ${summary.judged}건`;
  document.getElementById("statRented").textContent = `${summary.rented}건`;

  const container = document.getElementById("reportListContainer");
  container.innerHTML = "";

  const items = Array.isArray(data.items) ? data.items : [];
  if (items.length === 0) {
    container.innerHTML = `
      <div class="empty-rec-box">
        해당 주차에 확인한 대여소 예측 기록이 없습니다.<br />
        대여소 추천 결과에서 상세 화면을 열면 자동으로 기록됩니다.
      </div>
    `;
    return;
  }

  items.forEach((item) => {
    const availPct = Math.round((1 - item.risk_probability) * 100);
    const riskPct = Math.round(item.risk_probability * 100);

    let outcomeLabel = "판정 대기 중";
    let outcomeClass = "pending";
    if (item.outcome === "hit") {
      outcomeLabel = "예측 적중";
      outcomeClass = "hit";
    } else if (item.outcome === "miss") {
      outcomeLabel = "예측 불일치";
      outcomeClass = "miss";
    } else if (item.outcome === "unknown") {
      outcomeLabel = "판정 불가";
      outcomeClass = "unknown";
    }

    const actualText =
      item.actual_inventory !== null && item.actual_inventory !== undefined
        ? ` · 실제 수량 ${item.actual_inventory}대`
        : "";

    const card = document.createElement("article");
    card.className = "report-item-card";
    card.innerHTML = `
      <div class="report-item-main">
        <div class="report-item-top">
          <span class="outcome-badge ${outcomeClass}">${outcomeLabel}</span>
          <span style="font-size:0.85rem; color:#64748b;">${item.horizon_hours}시간 뒤 예측</span>
        </div>
        <h2 class="report-station-name">${item.station_name}</h2>
        <div class="report-meta">
          이용 기준 시각: ${formatKstDateTime(item.target_at)}${actualText}<br />
          예측 당시 1대 이상 확률 <strong>${availPct}%</strong> (0대 위험 ${riskPct}%)
        </div>
      </div>
      <div class="report-item-actions">
        <button type="button" class="rented-btn ${item.rented === true ? "active-rented" : ""}" data-action="rented-true">
          대여함
        </button>
        <button type="button" class="rented-btn ${item.rented === false ? "active-not-rented" : ""}" data-action="rented-false">
          미대여
        </button>
        <button type="button" class="delete-view-btn" data-action="delete">삭제</button>
      </div>
    `;

    card.querySelector('[data-action="rented-true"]').addEventListener("click", async () => {
      const nextRented = item.rented === true ? null : true;
      await updateViewRentedStatus(item.id, nextRented, data.week);
    });

    card.querySelector('[data-action="rented-false"]').addEventListener("click", async () => {
      const nextRented = item.rented === false ? null : false;
      await updateViewRentedStatus(item.id, nextRented, data.week);
    });

    card.querySelector('[data-action="delete"]').addEventListener("click", async () => {
      await deleteSingleView(item.id, data.week);
    });

    container.appendChild(card);
  });
}

async function updateViewRentedStatus(viewId, rentedValue, currentWeek) {
  if (USE_MOCK) {
    const target = mockReportState.items.find((it) => it.id === viewId);
    if (target) target.rented = rentedValue;
    await loadAndRenderReport(currentWeek);
    return;
  }

  try {
    const res = await apiFetch(`/api/me/views/${viewId}`, {
      method: "PATCH",
      body: JSON.stringify({ rented: rentedValue })
    });

    if (res.status === 409) {
      alert("이용 예정 시각이 지난 후에만 대여 여부를 표시할 수 있습니다.");
      return;
    }
    if (!res.ok) throw new Error("상태 변경 실패");
    await loadAndRenderReport(currentWeek);
  } catch (e) {
    showBanner("reportBanner", "대여 여부 저장에 실패했습니다.", true);
  }
}

async function deleteSingleView(viewId, currentWeek) {
  if (USE_MOCK) {
    mockReportState.items = mockReportState.items.filter((it) => it.id !== viewId);
    await loadAndRenderReport(currentWeek);
    return;
  }

  try {
    const res = await apiFetch(`/api/me/views/${viewId}`, { method: "DELETE" });
    if (res.ok || res.status === 204) {
      await loadAndRenderReport(currentWeek);
    }
  } catch (e) {
    showBanner("reportBanner", "기록 삭제에 실패했습니다.", true);
  }
}

function getSavedFavorites() {
  try {
    return JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) || "[]");
  } catch (e) {
    return [];
  }
}

function saveLocalFavorite(station) {
  const savedList = getSavedFavorites();
  if (!savedList.some((item) => item.station_id === station.station_id)) {
    savedList.push({
      station_id: station.station_id,
      name: station.name || station.station_id,
      latest_inventory: station.latest_inventory ?? null,
      available_probability: calcAvailableProb(station)
    });
    localStorage.setItem(FAVORITES_STORAGE_KEY, JSON.stringify(savedList));
  }
}

function showBanner(bannerId, msg, isError, retryFn) {
  const banner = document.getElementById(bannerId);
  if (!banner) return;
  banner.className = isError ? "status-banner error" : "status-banner";
  banner.innerHTML = `<span>${msg}</span>`;
  if (isError && typeof retryFn === "function") {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "retry-btn";
    btn.textContent = "다시 시도";
    btn.addEventListener("click", retryFn);
    banner.appendChild(btn);
  }
  banner.hidden = false;
}

function hideBanner(bannerId) {
  const banner = document.getElementById(bannerId);
  if (banner) banner.hidden = true;
}