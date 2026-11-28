# Build context: demo/ (so the shared page template is available).
FROM python:3.12-slim
WORKDIR /app/shop-python
COPY shop-python/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY shop-python/shop.py ./
COPY shared /app/shared
RUN useradd --system --uid 10001 shop
USER shop
ENV PORT=3002 PYTHONUNBUFFERED=1
EXPOSE 3002
CMD ["python", "shop.py"]
