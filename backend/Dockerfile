# CycleOn 백엔드 이미지. API(uvicorn)와 수집기가 같은 이미지를 쓰고, 실행 명령만 다르다.
FROM python:3.12-slim

# .pyc 파일을 만들지 않고, 로그를 버퍼 없이 바로 출력한다(docker logs에서 즉시 보이게)
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

# 의존성 먼저: requirements.txt가 바뀌지 않으면 이 층은 캐시를 써서 다시 설치하지 않는다
COPY requirements.txt .
# tzdata: app/core/time.py의 ZoneInfo("Asia/Seoul")가 쓰는 시간대 데이터(slim 이미지에는 없을 수 있음)
RUN pip install --no-cache-dir -r requirements.txt tzdata

# 필요한 것만 명시적으로 복사한다. .env(비밀값)나 .venv가 이미지에 들어가지 않도록 COPY . . 을 쓰지 않는다
COPY alembic.ini .
COPY migrations ./migrations
COPY app ./app

# root가 아닌 사용자로 실행한다
RUN useradd --create-home --uid 10001 cycleon
USER cycleon

EXPOSE 8100
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8100"]
