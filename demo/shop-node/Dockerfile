# Build context: demo/ (so the shared page template is available).
FROM node:22-alpine
WORKDIR /app/shop-node
COPY shop-node/package.json shop-node/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund
COPY shop-node/server.mjs ./
COPY shared /app/shared
USER node
ENV PORT=3001
EXPOSE 3001
CMD ["node", "server.mjs"]
