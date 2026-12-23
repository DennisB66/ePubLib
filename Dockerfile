# ePubLib in a container, for example on a Synology NAS (Container Manager).
# Builds for whatever processor the NAS has (Intel/AMD or ARM).
FROM python:3.12-slim

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt waitress==3.0.2

COPY app.py epub_meta.py pdf_meta.py ./
COPY static ./static

# The library (database, books, covers, deleted books) lives in /data, which
# docker-compose.yml connects to a folder on the NAS so it survives updates.
ENV EPUBLIB_DATA=/data \
    EPUBLIB_REQUIRE_PASSWORD=1 \
    EPUBLIB_OPEN_IN_APP=0 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
VOLUME /data
EXPOSE 5000

# waitress is a production web server; it serves the app to the whole network.
CMD ["waitress-serve", "--listen=0.0.0.0:5000", "--threads=8", "--call", "app:create_app"]
