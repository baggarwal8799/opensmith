# Build context: demo/ (so the shared page template is available).
FROM golang:1.26-alpine AS build
WORKDIR /src
COPY shop-go/go.mod shop-go/go.sum ./
RUN go mod download
COPY shop-go/main.go ./
RUN CGO_ENABLED=0 go build -o /shop .

FROM alpine:3.22
COPY --from=build /shop /usr/local/bin/shop
COPY shared /app/shared
ENV PORT=3003 PAGE_TEMPLATE=/app/shared/page.html
USER 10001
EXPOSE 3003
CMD ["shop"]
