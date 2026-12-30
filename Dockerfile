FROM python:3.12-alpine

WORKDIR /app
COPY zondup.py /app/zondup.py

ENV API_URL=https://zondup.ru
ENTRYPOINT ["python3", "/app/zondup.py", "mcp"]
