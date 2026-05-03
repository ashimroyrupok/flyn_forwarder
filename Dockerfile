FROM python:3.11-slim

WORKDIR /app

COPY . /app

RUN pip install --no-cache-dir requests beautifulsoup4 lxml

CMD ["python", "index.py"]
