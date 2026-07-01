FROM python:3.12-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY server.py .

ENV MCP_TRANSPORT=streamable-http
# Railway inyecta PORT automáticamente; 8000 es solo el fallback local.
ENV PORT=8000

CMD ["python", "server.py"]
