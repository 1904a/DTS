FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /workspace
VOLUME ["/workspace"]
EXPOSE 8765

CMD ["python", "-B", "main.py", "serve", "--host", "0.0.0.0", "--root", "/workspace", "--port", "8765"]
