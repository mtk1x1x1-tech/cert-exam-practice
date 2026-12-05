FROM python:3.11-slim

LABEL maintainer="Exam System"
LABEL version="1.3.18"
LABEL description="資訊安全認證練習測驗系統"

RUN apt-get update && apt-get install -y \
    gcc \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY . .

# 保留預設題庫副本（mount 覆蓋時可復原）
RUN cp -r /app/question_banks /app/question_banks.default && \
    mkdir -p /app/data

COPY entrypoint.sh /entrypoint.sh
RUN chmod +x /entrypoint.sh

ENTRYPOINT ["/entrypoint.sh"]

ENV PYTHONPATH=/app
ENV PYTHONUNBUFFERED=1

EXPOSE 5005

HEALTHCHECK --interval=30s --timeout=10s --start-period=5s --retries=3 \
    CMD curl -f http://localhost:5005/ || exit 1

CMD ["python", "app.py"]
