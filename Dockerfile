FROM node:22-alpine

WORKDIR /app
COPY server.js ./
COPY web ./web

ENV CCWEB_WORKDIR=/data \
    CCWEB_STORE=/data/.ccweb

EXPOSE 8080
CMD ["node", "server.js"]
