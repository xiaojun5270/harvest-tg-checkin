FROM python:3.12-slim

ARG TG_BUILD_REVISION
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 TG_DATA_DIR=/data TG_BUILD_REVISION=${TG_BUILD_REVISION}
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && groupadd --gid 10001 tgcheckin \
    && useradd --uid 10001 --gid 10001 --no-create-home tgcheckin \
    && install -d -m 0700 -o tgcheckin -g tgcheckin /data
COPY tg_checkin ./tg_checkin
USER 10001:10001
EXPOSE 8787
CMD ["uvicorn", "tg_checkin.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8787", "--workers", "1", "--no-access-log"]
