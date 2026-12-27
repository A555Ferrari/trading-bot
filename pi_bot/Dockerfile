FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=UTC
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY bot ./bot
COPY tests ./tests
COPY config.yaml .
COPY variants ./variants
RUN useradd -m bot && mkdir -p data reports && chown -R bot /app
USER bot
CMD ["python", "-m", "bot.main"]
