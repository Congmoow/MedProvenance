# syntax=docker/dockerfile:1.7

ARG GO_IMAGE=golang:1.25-alpine

FROM ${GO_IMAGE} AS minio-builder
ARG MINIO_COMMIT=9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a
WORKDIR /src
RUN apk add --no-cache ca-certificates git
RUN mkdir minio \
    && cd minio \
    && git init \
    && git remote add origin https://github.com/minio/minio.git \
    && git fetch --depth=1 origin "$MINIO_COMMIT" \
    && git checkout --detach FETCH_HEAD
WORKDIR /src/minio
RUN CGO_ENABLED=0 go build -trimpath -tags netgo -ldflags "-s -w" -o /out/minio .

FROM ${GO_IMAGE} AS mc-builder
ARG MC_COMMIT=7394ce0dd2a80935aded936b09fa12cbb3cb8096
WORKDIR /src
RUN apk add --no-cache ca-certificates git
RUN mkdir mc \
    && cd mc \
    && git init \
    && git remote add origin https://github.com/minio/mc.git \
    && git fetch --depth=1 origin "$MC_COMMIT" \
    && git checkout --detach FETCH_HEAD
WORKDIR /src/mc
RUN CGO_ENABLED=0 go build -trimpath -tags netgo -ldflags "-s -w" -o /out/mc .

FROM alpine:3.22
ARG MINIO_COMMIT=9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a
ARG MC_COMMIT=7394ce0dd2a80935aded936b09fa12cbb3cb8096
RUN apk add --no-cache ca-certificates wget \
    && mkdir -p /data /usr/share/licenses/minio /root/.mc
COPY --from=minio-builder /out/minio /usr/local/bin/minio
COPY --from=minio-builder /src/minio/LICENSE /usr/share/licenses/minio/LICENSE
COPY --from=mc-builder /out/mc /usr/local/bin/mc
COPY --from=mc-builder /src/mc/LICENSE /usr/share/licenses/minio-mc/LICENSE
COPY NOTICE /tmp/minio-NOTICE
RUN printf '\nServer commit: %s\nClient commit: %s\n' "$MINIO_COMMIT" "$MC_COMMIT" >> /tmp/minio-NOTICE \
    && mv /tmp/minio-NOTICE /usr/share/licenses/minio/NOTICE

ENV PATH="/usr/local/bin:${PATH}"
WORKDIR /data
HEALTHCHECK --interval=5s --timeout=3s --retries=15 \
    CMD wget -qO- http://127.0.0.1:9000/minio/health/live >/dev/null || exit 1
ENTRYPOINT ["/usr/local/bin/minio"]
