# Build context: demo/ (so the shared page template is available).
FROM node:22-alpine AS build
WORKDIR /app/shop-web
COPY shop-web/package.json shop-web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY shop-web/src ./src
COPY shop-web/public ./public
RUN npm run build

FROM nginx:1.29-alpine
COPY --from=build /app/shop-web/public /usr/share/nginx/html
COPY shared/page.html /usr/share/nginx/html/page.html
COPY shop-web/entrypoint.sh /entrypoint.sh
EXPOSE 80
ENTRYPOINT ["/entrypoint.sh"]
