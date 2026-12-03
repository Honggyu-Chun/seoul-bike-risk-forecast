// =========================================================
// 설정: config.js 파일에서 환경 변수를 불러옵니다.
// =========================================================
const USE_MOCK = typeof CONFIG !== "undefined" ? CONFIG.USE_MOCK : true;
const API_BASE_URL = typeof CONFIG !== "undefined" ? CONFIG.API_BASE_URL : "http://127.0.0.1:8100";
const FAVORITES_STORAGE_KEY = "cycleon_favorites";

// 공통 API 호출 함수 (세션 쿠키 cycleon_session 자동 포함)
async function accountApiFetch(path, options = {}) {
  const isBinary = options.body instanceof Blob || options.body instanceof File;
  const headers = {
    ...(isBinary
      ? { "Content-Type": options.body.type || "application/octet-stream" }
      : options.body
      ? { "Content-Type": "application/json" }
      : {}),
    ...(options.headers || {})
  };

  return fetch(`${API_BASE_URL}${path}`, {
    ...options,
    headers,
    credentials: "include"
  });
}

// 백엔드 오류 응답({"error": {"code", "message"}}) 추출
async function parseErrorMessage(response, fallbackMsg) {
  try {
    const data = await response.json();
    if (data && data.error && data.error.message) {
      return data.error.message;
    }
  } catch (e) {}
  return fallbackMsg;
}

// 로그인/가입 직후 브라우저에 저장해 둔 게스트 즐겨찾기를 서버로 옮기기 (POST /api/me/favorites/import)
async function importGuestFavoritesToServer() {
  try {
    const raw = localStorage.getItem(FAVORITES_STORAGE_KEY);
    if (!raw) return;
    const list = JSON.parse(raw);
    if (!Array.isArray(list) || list.length === 0) return;

    const stationIds = list
      .map((item) => (typeof item === "string" ? item : item.station_id))
      .filter(Boolean);

    if (stationIds.length === 0) return;

    const res = await accountApiFetch("/api/me/favorites/import", {
      method: "POST",
      body: JSON.stringify({ station_ids: stationIds })
    });

    if (res.ok) {
      localStorage.removeItem(FAVORITES_STORAGE_KEY);
    }
  } catch (e) {}
}

// 즐겨찾기 항목의 실시간 자전거 수 및 1시간 뒤 확률 포맷팅 (favorites.py)
function formatFavoriteLiveBadge(item) {
  const inv =
    item.latest_inventory !== null && item.latest_inventory !== undefined
      ? `현재 ${item.latest_inventory}대`
      : "현재 수량 확인 중";

  let availProb = null;
  if (typeof item.available_probability === "number") {
    availProb = item.available_probability;
  } else if (typeof item.risk_probability === "number") {
    availProb = 1 - item.risk_probability;
  } else if (Array.isArray(item.predictions) && item.predictions.length > 0) {
    const first = item.predictions[0];
    if (typeof first.available_probability === "number") {
      availProb = first.available_probability;
    } else if (typeof first.risk_probability === "number") {
      availProb = 1 - first.risk_probability;
    }
  }

  const probText =
    availProb !== null
      ? `1시간 뒤 1대 이상 확률 ${Math.round(availProb * 100)}%`
      : "예측 정보 대기";

  return `${inv} · ${probText}`;
}

/* =========================================================
   1. 로그인 화면 (login.html -> POST /api/auth/login)
========================================================= */
document.addEventListener("DOMContentLoaded", function () {
  const loginForm = document.getElementById("loginForm");
  const userId = document.getElementById("userId");
  const password = document.getElementById("password");

  if (!loginForm) return;

  loginForm.addEventListener("submit", async function (event) {
    event.preventDefault();

    const idValue = userId.value.trim();
    const passwordValue = password.value;

    if (idValue === "") {
      alert("아이디를 입력해주세요.");
      userId.focus();
      return;
    }

    if (passwordValue.trim() === "") {
      alert("비밀번호를 입력해주세요.");
      password.focus();
      return;
    }

    if (USE_MOCK) {
      alert("모의 로그인 완료! (실제 서버 연동 시 USE_MOCK = false로 전환)");
      window.location.href = "index.html";
      return;
    }

    try {
      const res = await accountApiFetch("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({
          login_id: idValue,
          password: passwordValue
        })
      });

      if (!res.ok) {
        const msg = await parseErrorMessage(res, "아이디 또는 비밀번호가 맞지 않습니다.");
        alert(msg);
        return;
      }

      await importGuestFavoritesToServer();
      window.location.href = "index.html";
    } catch (e) {
      alert("서버에 연결할 수 없습니다. 잠시 후 다시 시도해주세요.");
    }
  });
});

/* =========================================================
   2. 회원가입 화면 (signup.html -> POST /api/auth/signup)
========================================================= */
document.addEventListener("DOMContentLoaded", function () {
  const signupForm = document.getElementById("signupForm");
  if (!signupForm) return;

  signupForm.addEventListener("submit", async function (event) {
    event.preventDefault();

    const idInput =
      document.getElementById("signupId") ||
      document.getElementById("loginId") ||
      document.getElementById("userId");
    const emailInput = document.getElementById("signupEmail");
    const passwordInput = document.getElementById("signupPassword");
    const confirmInput = document.getElementById("confirmPassword");

    const loginId = idInput ? idInput.value.trim().toLowerCase() : "";
    const email = emailInput ? emailInput.value.trim() : "";
    const password = passwordInput ? passwordInput.value : "";
    const confirmPassword = confirmInput ? confirmInput.value : "";

    if (!loginId) {
      alert("아이디(영문 소문자·숫자·_ 4~20자)를 입력해주세요.");
      if (idInput) idInput.focus();
      return;
    }

    if (!/^[a-z0-9_]{4,20}$/.test(loginId)) {
      alert("아이디는 영문 소문자, 숫자, 밑줄(_)만 사용하여 4~20자로 입력해주세요.");
      if (idInput) idInput.focus();
      return;
    }

    if (!password) {
      alert("비밀번호를 입력해주세요.");
      return;
    }

    if (password !== confirmPassword) {
      alert("비밀번호가 일치하지 않습니다.");
      return;
    }

    if (USE_MOCK) {
      alert("모의 회원가입 완료! (실제 서버 연동 시 USE_MOCK = false로 전환)");
      window.location.href = "index.html";
      return;
    }

    try {
      const res = await accountApiFetch("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          login_id: loginId,
          password: password,
          email: email || null
        })
      });

      if (!res.ok) {
        const msg = await parseErrorMessage(res, "회원가입에 실패했습니다. 입력값을 확인해주세요.");
        alert(msg);
        return;
      }

      await importGuestFavoritesToServer();
      alert("회원가입이 완료되었습니다!");
      window.location.href = "index.html";
    } catch (e) {
      alert("서버에 연결할 수 없습니다. 잠시 후 다시 시도해주세요.");
    }
  });
});

/* =========================================================
   3. 비밀번호 찾기 및 재설정 화면
      - forgot-password.html -> POST /api/auth/password-reset
      - reset-password.html  -> POST /api/auth/password-reset/confirm
========================================================= */
document.addEventListener("DOMContentLoaded", function () {
  const forgotForm = document.getElementById("forgotPasswordForm");

  if (forgotForm) {
    forgotForm.addEventListener("submit", async function (event) {
      event.preventDefault();

      const identifier = document.getElementById("resetEmail").value.trim();
      const message = document.getElementById("resetEmailMessage");

      if (!identifier) {
        alert("아이디 또는 인증된 이메일을 입력해주세요.");
        return;
      }

      if (USE_MOCK) {
        message.textContent = "모의 요청 완료! 실제 서버 연결 시 재설정 메일이 발송됩니다.";
        message.hidden = false;
        return;
      }

      try {
        const res = await accountApiFetch("/api/auth/password-reset", {
          method: "POST",
          body: JSON.stringify({ login_id_or_email: identifier })
        });

        if (res.status === 202 || res.ok) {
          message.textContent =
            "입력하신 아이디 또는 인증된 이메일이 등록되어 있다면 비밀번호 재설정 메일을 보냈습니다. 메일함을 확인해주세요.";
          message.hidden = false;
        } else {
          const msg = await parseErrorMessage(res, "요청을 처리하지 못했습니다.");
          alert(msg);
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  const resetForm = document.getElementById("resetPasswordForm");

  if (resetForm) {
    resetForm.addEventListener("submit", async function (event) {
      event.preventDefault();

      const password = document.getElementById("newPassword").value;
      const confirm = document.getElementById("newPasswordConfirm").value;

      if (password !== confirm) {
        alert("비밀번호가 일치하지 않습니다.");
        return;
      }

      const params = new URLSearchParams(window.location.search);
      const token = params.get("token");

      if (USE_MOCK) {
        alert("모의 비밀번호 재설정 완료!");
        window.location.href = "login.html";
        return;
      }

      if (!token) {
        alert("유효하지 않은 접근입니다. 이메일의 재설정 링크를 통해 다시 접속해주세요.");
        return;
      }

      try {
        const res = await accountApiFetch("/api/auth/password-reset/confirm", {
          method: "POST",
          body: JSON.stringify({
            token: token,
            new_password: password
          })
        });

        if (res.status === 204 || res.ok) {
          alert("비밀번호가 성공적으로 변경되었습니다. 새 비밀번호로 로그인해주세요.");
          window.location.href = "login.html";
        } else {
          const msg = await parseErrorMessage(res, "링크가 만료되었거나 비밀번호 규칙에 맞지 않습니다.");
          alert(msg);
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }
});

/* =========================================================
   4. 프로필 설정 화면 (profile.html)
      - GET/PATCH/DELETE /api/me
      - PUT/DELETE /api/me/avatar
      - PUT /api/me/password, POST /api/auth/logout, POST /api/me/logout-all
      - PUT /api/me/email, POST /api/me/email/verification, POST /api/auth/email/verify
      - GET/PATCH/DELETE /api/me/favorites, PUT /api/me/favorites/order
========================================================= */
document.addEventListener("DOMContentLoaded", async function () {
  const editBtn = document.getElementById("editProfileBtn");
  const nickname = document.getElementById("profileNickname");
  const bio = document.getElementById("profileBio");
  const favoritesList = document.getElementById("favoritesList");

  if (!editBtn && !nickname && !favoritesList) return;

  let currentFavorites = [];

  // URL에 이메일 인증 토큰(?token=...)이 있다면 자동 인증 처리
  const urlParams = new URLSearchParams(window.location.search);
  const verifyToken = urlParams.get("token");
  if (verifyToken && !USE_MOCK) {
    try {
      const verifyRes = await accountApiFetch("/api/auth/email/verify", {
        method: "POST",
        body: JSON.stringify({ token: verifyToken })
      });
      if (verifyRes.status === 204 || verifyRes.ok) {
        alert("이메일 인증이 완료되었습니다!");
        window.history.replaceState({}, "", window.location.pathname);
      }
    } catch (e) {}
  }

  async function loadProfileAndFavorites() {
    if (USE_MOCK) {
      renderProfileFavoritesFromLocal();
      return;
    }

    try {
      const [meRes, favRes] = await Promise.all([
        accountApiFetch("/api/me"),
        accountApiFetch("/api/me/favorites")
      ]);

      if (meRes.status === 401) {
        alert("로그인이 필요한 페이지입니다.");
        window.location.href = "login.html";
        return;
      }

      if (meRes.ok) {
        const profile = await meRes.json();
        const displayName = profile.nickname || profile.login_id;

        const headerUser = document.getElementById("headerUserName");
        if (headerUser) headerUser.textContent = `${displayName}님`;
        if (nickname) nickname.textContent = displayName;
        if (bio) bio.textContent = profile.bio || "소개가 아직 없습니다.";

        const loginIdEl = document.getElementById("profileLoginId");
        if (loginIdEl) loginIdEl.textContent = `아이디 ${profile.login_id}`;

        const emailEl = document.getElementById("profileEmail");
        const emailStatusEl = document.getElementById("profileEmailStatus");
        if (emailEl) {
          emailEl.textContent = profile.email || "등록된 복구용 이메일 없음";
        }
        if (emailStatusEl) {
          if (!profile.email) {
            emailStatusEl.textContent = "이메일을 등록하고 인증하면 비밀번호 찾기에 쓸 수 있어요";
          } else if (profile.email_verified) {
            emailStatusEl.textContent = "인증 완료 · 비밀번호 찾기에 사용할 수 있어요";
            emailStatusEl.style.color = "#15803d";
          } else {
            emailStatusEl.textContent = "인증 전 · 비밀번호 찾기에 쓸 수 없어요";
            emailStatusEl.style.color = "";
          }
        }

        const avatar = document.getElementById("profileAvatar") || document.querySelector(".profile-avatar");
        const deleteAvatarBtn = document.getElementById("deleteAvatarBtn");
        if (avatar) {
          if (profile.avatar_url) {
            avatar.innerHTML = `<img src="${API_BASE_URL}${profile.avatar_url}" alt="프로필 사진" style="width:100%;height:100%;object-fit:cover;border-radius:50%;">`;
            if (deleteAvatarBtn) deleteAvatarBtn.hidden = false;
          } else {
            avatar.textContent = displayName.charAt(0);
            if (deleteAvatarBtn) deleteAvatarBtn.hidden = true;
          }
        }
      }

      if (favRes.ok && favoritesList) {
        const favData = await favRes.json();
        currentFavorites = favData.items || [];
        renderServerFavoritesList(currentFavorites);
      }
    } catch (e) {
      renderProfileFavoritesFromLocal();
    }
  }

  function renderServerFavoritesList(items) {
    if (!favoritesList) return;
    if (items.length === 0) {
      favoritesList.innerHTML = `<div class="favorite-item" style="color:#64748b;">저장된 즐겨찾기 대여소가 없습니다.</div>`;
      return;
    }

    favoritesList.innerHTML = items
      .map((item, idx) => {
        const title = item.alias
          ? `${item.alias} (${item.name || item.station_id})`
          : (item.name || item.station_id);
        const liveStatusText = formatFavoriteLiveBadge(item);
        return `
          <div class="favorite-item" data-station-id="${item.station_id}" data-index="${idx}">
            <div style="display:flex; flex-direction:column; gap:3px;">
              <span class="favorite-name" style="cursor:pointer; font-weight:600;" title="클릭 시 대여소 상세 보기">${title}</span>
              <small style="font-size:0.78rem; color:#16a34a; font-weight:500;">${liveStatusText}</small>
            </div>
            <div style="display:flex; gap:4px; align-items:center;">
              <button type="button" class="favorite-move-up" title="위로" style="font-size:0.75rem;padding:4px 6px;cursor:pointer;" ${idx === 0 ? "disabled" : ""}>▲</button>
              <button type="button" class="favorite-move-down" title="아래로" style="font-size:0.75rem;padding:4px 6px;cursor:pointer;" ${idx === items.length - 1 ? "disabled" : ""}>▼</button>
              <button type="button" class="favorite-alias-btn" style="font-size:0.8rem;padding:4px 8px;cursor:pointer;">별칭</button>
              <button type="button" class="favorite-delete">삭제</button>
            </div>
          </div>
        `;
      })
      .join("");
  }

  function renderProfileFavoritesFromLocal() {
    if (!favoritesList) return;
    try {
      const saved = JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) || "[]");
      if (saved.length > 0) {
        currentFavorites = saved;
        renderServerFavoritesList(saved);
        return;
      }
      // 모의 모드 기본 샘플 표시
      currentFavorites = [
        { station_id: "ST-MOCK-1", name: "강남역 2번출구 앞", latest_inventory: 8, available_probability: 0.88 },
        { station_id: "ST-MOCK-2", name: "역삼역 3번출구", latest_inventory: 5, available_probability: 0.80 },
        { station_id: "ST-MOCK-3", name: "선릉역 1번출구", latest_inventory: 3, available_probability: 0.72 }
      ];
      renderServerFavoritesList(currentFavorites);
    } catch (e) {}
  }

  await loadProfileAndFavorites();

  // 프로필 닉네임·소개 편집 (PATCH /api/me)
  if (editBtn) {
    editBtn.addEventListener("click", async function () {
      const currentName = nickname ? nickname.textContent : "";
      const newName = prompt("새 닉네임을 입력해주세요 (2~12자).", currentName);
      if (newName === null) return;

      const trimmedName = newName.trim();
      if (trimmedName.length < 2 || trimmedName.length > 12) {
        alert("닉네임은 2~12자로 입력해주세요.");
        return;
      }

      const currentBio = bio ? bio.textContent : "";
      const newBio = prompt("새 소개를 입력해주세요 (50자 이하).", currentBio);
      if (newBio === null) return;

      const trimmedBio = newBio.trim();
      if (trimmedBio.length > 50) {
        alert("소개는 50자 이하로 입력해주세요.");
        return;
      }

      if (USE_MOCK) {
        if (nickname) nickname.textContent = trimmedName;
        if (bio) bio.textContent = trimmedBio;
        const avatar = document.getElementById("profileAvatar") || document.querySelector(".profile-avatar");
        if (avatar && !avatar.querySelector("img")) {
          avatar.textContent = trimmedName.charAt(0);
        }
        alert("화면에 변경사항이 적용되었습니다.");
        return;
      }

      try {
        const res = await accountApiFetch("/api/me", {
          method: "PATCH",
          body: JSON.stringify({
            nickname: trimmedName,
            bio: trimmedBio || null
          })
        });

        if (!res.ok) {
          alert(await parseErrorMessage(res, "프로필 수정에 실패했습니다."));
          return;
        }

        await loadProfileAndFavorites();
        alert("프로필이 저장되었습니다.");
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 프로필 사진 업로드 및 삭제 (PUT / DELETE /api/me/avatar)
  const uploadAvatarBtn = document.getElementById("uploadAvatarBtn");
  const deleteAvatarBtn = document.getElementById("deleteAvatarBtn");
  const avatarFileInput = document.getElementById("avatarFileInput");

  if (uploadAvatarBtn && avatarFileInput) {
    uploadAvatarBtn.addEventListener("click", () => avatarFileInput.click());

    avatarFileInput.addEventListener("change", async function () {
      const file = avatarFileInput.files && avatarFileInput.files[0];
      if (!file) return;

      if (file.size > 5 * 1024 * 1024) {
        alert("프로필 사진은 5MB 이하만 업로드할 수 있습니다.");
        avatarFileInput.value = "";
        return;
      }

      if (USE_MOCK) {
        alert("모의 모드입니다. 실제 서버 연결 시 프로필 사진이 업로드됩니다.");
        avatarFileInput.value = "";
        return;
      }

      try {
        const res = await accountApiFetch("/api/me/avatar", {
          method: "PUT",
          body: file
        });

        if (!res.ok) {
          alert(await parseErrorMessage(res, "프로필 사진 업로드에 실패했습니다. (JPEG/PNG/WEBP만 가능)"));
          return;
        }

        await loadProfileAndFavorites();
        alert("프로필 사진이 변경되었습니다.");
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      } finally {
        avatarFileInput.value = "";
      }
    });
  }

  if (deleteAvatarBtn) {
    deleteAvatarBtn.addEventListener("click", async function () {
      if (!confirm("프로필 사진을 삭제하고 기본 이미지로 되돌리시겠습니까?")) return;
      if (USE_MOCK) return;

      try {
        const res = await accountApiFetch("/api/me/avatar", { method: "DELETE" });
        if (res.ok || res.status === 204) {
          await loadProfileAndFavorites();
          alert("프로필 사진이 삭제되었습니다.");
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 즐겨찾기 상세 이동·순서 변경·별칭 수정·삭제
  if (favoritesList) {
    favoritesList.addEventListener("click", async function (event) {
      const itemEl = event.target.closest(".favorite-item");
      if (!itemEl) return;
      const stationId = itemEl.dataset.stationId;
      const idx = Number(itemEl.dataset.index);

      // 대여소 이름 클릭 시 상세 화면으로 이동
      if (event.target.closest(".favorite-name") && stationId) {
        const selected = currentFavorites[idx] || { station_id: stationId };
        sessionStorage.setItem("selectedStationDetail", JSON.stringify(selected));
        window.location.href = "station-detail.html";
        return;
      }

      // 순서 이동 (▲ / ▼)
      if ((event.target.closest(".favorite-move-up") || event.target.closest(".favorite-move-down")) && stationId) {
        const swapIdx = event.target.closest(".favorite-move-up") ? idx - 1 : idx + 1;
        if (swapIdx < 0 || swapIdx >= currentFavorites.length) return;

        const reordered = [...currentFavorites];
        [reordered[idx], reordered[swapIdx]] = [reordered[swapIdx], reordered[idx]];

        if (USE_MOCK) {
          currentFavorites = reordered;
          renderServerFavoritesList(currentFavorites);
          return;
        }

        try {
          const res = await accountApiFetch("/api/me/favorites/order", {
            method: "PUT",
            body: JSON.stringify({
              station_ids: reordered.map((it) => it.station_id)
            })
          });
          if (res.ok) {
            await loadProfileAndFavorites();
          } else {
            alert(await parseErrorMessage(res, "순서 변경에 실패했습니다."));
          }
        } catch (e) {
          alert("서버 연결에 실패했습니다.");
        }
        return;
      }

      // 별칭 수정
      if (event.target.closest(".favorite-alias-btn") && stationId) {
        const newAlias = prompt("새 별칭을 입력해주세요 (20자 이하, 비우면 별칭 삭제).");
        if (newAlias === null) return;

        if (!USE_MOCK) {
          const res = await accountApiFetch(`/api/me/favorites/${encodeURIComponent(stationId)}`, {
            method: "PATCH",
            body: JSON.stringify({ alias: newAlias.trim() || null })
          });
          if (res.ok) {
            await loadProfileAndFavorites();
          } else {
            alert(await parseErrorMessage(res, "별칭 수정에 실패했습니다."));
          }
        }
        return;
      }

      // 삭제
      const deleteBtn = event.target.closest(".favorite-delete");
      if (!deleteBtn) return;

      if (!confirm("즐겨찾기에서 삭제하시겠습니까?")) return;

      if (USE_MOCK || !stationId) {
        currentFavorites = currentFavorites.filter((s) => s.station_id !== stationId);
        renderServerFavoritesList(currentFavorites);
        if (stationId) {
          const saved = JSON.parse(localStorage.getItem(FAVORITES_STORAGE_KEY) || "[]");
          localStorage.setItem(
            FAVORITES_STORAGE_KEY,
            JSON.stringify(saved.filter((s) => s.station_id !== stationId))
          );
        }
        return;
      }

      try {
        const res = await accountApiFetch(`/api/me/favorites/${encodeURIComponent(stationId)}`, {
          method: "DELETE"
        });
        if (res.ok || res.status === 204) {
          await loadProfileAndFavorites();
        } else {
          alert(await parseErrorMessage(res, "삭제에 실패했습니다."));
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 복구용 이메일 등록 및 인증 메일 발송 (PUT /api/me/email + POST /api/me/email/verification)
  const verifyBtn = document.getElementById("verifyEmailBtn");
  if (verifyBtn) {
    verifyBtn.addEventListener("click", async function () {
      if (USE_MOCK) {
        alert("모의 모드입니다. 실제 서버 연결 시 인증 메일이 발송됩니다.");
        return;
      }

      const emailInput = prompt("인증받을 이메일 주소를 입력해주세요 (이미 등록된 경우 그대로 입력).");
      if (!emailInput || !emailInput.trim()) return;

      const pwdInput = prompt("본인 확인을 위해 현재 비밀번호를 입력해주세요.");
      if (!pwdInput) return;

      try {
        const updateRes = await accountApiFetch("/api/me/email", {
          method: "PUT",
          body: JSON.stringify({
            email: emailInput.trim(),
            password: pwdInput
          })
        });

        if (!updateRes.ok) {
          alert(await parseErrorMessage(updateRes, "이메일 등록에 실패했습니다."));
          return;
        }

        const sendRes = await accountApiFetch("/api/me/email/verification", {
          method: "POST"
        });

        if (sendRes.status === 204 || sendRes.ok) {
          alert("인증 메일을 발송했습니다. 메일함의 링크를 30분 안에 클릭해주세요.");
          await loadProfileAndFavorites();
        } else {
          alert(await parseErrorMessage(sendRes, "인증 메일 발송에 실패했습니다."));
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 비밀번호 변경 (PUT /api/me/password)
  const changePasswordBtn = document.getElementById("changePasswordBtn");
  if (changePasswordBtn) {
    changePasswordBtn.addEventListener("click", async function () {
      if (USE_MOCK) {
        alert("모의 모드입니다. 실제 서버 연결 시 비밀번호를 변경할 수 있습니다.");
        return;
      }

      const currentPassword = prompt("현재 비밀번호를 입력해주세요.");
      if (!currentPassword) return;

      const newPassword = prompt("새 비밀번호를 입력해주세요.");
      if (!newPassword) return;

      const confirmNew = prompt("새 비밀번호를 한 번 더 입력해주세요.");
      if (newPassword !== confirmNew) {
        alert("새 비밀번호가 일치하지 않습니다.");
        return;
      }

      try {
        const res = await accountApiFetch("/api/me/password", {
          method: "PUT",
          body: JSON.stringify({
            current_password: currentPassword,
            new_password: newPassword
          })
        });

        if (res.status === 204 || res.ok) {
          alert("비밀번호가 변경되었습니다.");
        } else {
          alert(await parseErrorMessage(res, "비밀번호 변경에 실패했습니다."));
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 모든 기기 로그아웃 (POST /api/me/logout-all)
  const logoutAllBtn = document.getElementById("logoutAllBtn");
  if (logoutAllBtn) {
    logoutAllBtn.addEventListener("click", async function () {
      if (!confirm("로그인된 모든 기기에서 로그아웃하시겠습니까?")) return;

      if (!USE_MOCK) {
        await accountApiFetch("/api/me/logout-all", { method: "POST" }).catch(() => {});
      }
      window.location.href = "login.html";
    });
  }

  // 회원 탈퇴 (DELETE /api/me)
  const deleteAccountBtn = document.getElementById("deleteAccountBtn");
  if (deleteAccountBtn) {
    deleteAccountBtn.addEventListener("click", async function () {
      if (!confirm("정말 탈퇴하시겠습니까? 저장된 즐겨찾기와 마이 리포트 기록이 모두 삭제되며 복구할 수 없습니다.")) {
        return;
      }

      if (USE_MOCK) {
        alert("모의 탈퇴 완료");
        window.location.href = "index.html";
        return;
      }

      const pwd = prompt("탈퇴 확인을 위해 현재 비밀번호를 입력해주세요.");
      if (!pwd) return;

      try {
        const res = await accountApiFetch("/api/me", {
          method: "DELETE",
          body: JSON.stringify({ password: pwd })
        });

        if (res.status === 204 || res.ok) {
          alert("회원 탈퇴가 완료되었습니다.");
          window.location.href = "index.html";
        } else {
          alert(await parseErrorMessage(res, "비밀번호가 맞지 않거나 탈퇴 처리에 실패했습니다."));
        }
      } catch (e) {
        alert("서버 연결에 실패했습니다.");
      }
    });
  }

  // 지도에서 즐겨찾기 추가 버튼 -> 메인 화면으로 이동
  const addBtn = document.getElementById("addFavoriteBtn");
  if (addBtn) {
    addBtn.addEventListener("click", function () {
      window.location.href = "index.html";
    });
  }

  // 로그아웃 (POST /api/auth/logout)
  const logoutBtn = document.getElementById("logoutBtn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", async function (event) {
      event.preventDefault();
      if (!USE_MOCK) {
        await accountApiFetch("/api/auth/logout", { method: "POST" }).catch(() => {});
      }
      window.location.href = "login.html";
    });
  }
});