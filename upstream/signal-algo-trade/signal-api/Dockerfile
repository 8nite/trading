FROM golang:1.22-alpine AS build
WORKDIR /src

COPY go.mod ./
COPY cmd ./cmd
COPY internal ./internal
COPY strategy ./strategy

RUN CGO_ENABLED=0 GOOS=linux GOARCH=amd64 go build -trimpath -ldflags="-s -w" -o /out/signal-api ./cmd/signal-api

FROM gcr.io/distroless/static-debian12:nonroot
WORKDIR /

COPY --from=build /out/signal-api /signal-api
COPY --from=build /src/strategy /strategy

ENV SERVER_ADDR=:8080
ENV DATA_FILE=/data/signals.jsonl
ENV DEFAULT_SIGNAL_TTL=5m
ENV MAX_SIGNAL_AGE=24h
ENV MAX_HISTORY_LIMIT=100

EXPOSE 8080
VOLUME ["/data"]

ENTRYPOINT ["/signal-api"]
