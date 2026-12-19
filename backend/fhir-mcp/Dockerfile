FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir fastapi uvicorn[standard] pydantic httpx
COPY . .
EXPOSE 8002
CMD ["python", "-m", "app.main"]
