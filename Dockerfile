FROM python:3.12-alpine

WORKDIR /app

COPY server.py ./
COPY web ./web

# на хостинге рабочая папка и настройки должны жить в постоянном томе
ENV CCWEB_WORKDIR=/data \
    CCWEB_STORE=/data/.ccweb \
    PYTHONUNBUFFERED=1

EXPOSE 8080

CMD ["python3", "server.py"]
