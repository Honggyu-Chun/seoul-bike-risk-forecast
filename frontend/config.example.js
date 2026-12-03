// 이 파일을 같은 폴더에 config.js로 복사해서 값을 채운다. config.js는 Git에 올리지 않는다(.gitignore).
// config.js가 없으면 main.js·script.js의 기본값(목업, http://127.0.0.1:8100)으로 동작한다.
//
// 로컬 개발: 아래 값 그대로(목업). 실제 백엔드에 붙이려면 USE_MOCK: false
// 배포(같은 주소에서 /api를 서비스): API_BASE_URL: "", USE_MOCK: false,
//   KAKAO_MAP_APP_KEY는 그 사이트 도메인을 등록한 카카오 앱의 JavaScript 키
// SEOUL_BIKE_API_KEY는 비워 둔다. 브라우저로 가는 값은 누구나 볼 수 있다(재고는 백엔드 API가 준다)

const CONFIG = {
  KAKAO_MAP_APP_KEY: "",
  SEOUL_BIKE_API_KEY: "",
  API_BASE_URL: "http://127.0.0.1:8100",
  USE_MOCK: true
};
