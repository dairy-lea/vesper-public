#!/usr/bin/env bash
set -e

# ============================================================
# VESPER SAFE BOOT SCRIPT (UPDATED FOR SHARED MEDIA)
# ============================================================

IMAGE_NAME="vesper"
CONTAINER_NAME="vesper"
PORT="8088"

# Resolve script directory (works no matter where you run it from)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

ENV_FILE="${SCRIPT_DIR}/.env"

# ✅ LOCAL (small stuff only)
DATA_DIR="${SCRIPT_DIR}/data"

# ✅ MOVED TO NAS (THIS FIXES YOUR 6GB IMAGE)
MEDIA_DIR="/mnt/deimos/shared-data/media"



# AutoFeed media path on the NAS (host)
AUTOFEED_DIR="/mnt/deimos/shared-data/autofeed_media"
# Where it will appear inside the container
AUTOFEED_MOUNT="/mnt/deimos/shared-data/autofeed_media"

# Meridian emoji database
MERIDIAN_DATA_DIR="/mnt/deimos/shared-data/data"

echo "📂 Using project directory: ${SCRIPT_DIR}"

# ------------------------------------------------------------
# HARD FAIL if .env is missing
# ------------------------------------------------------------
if [[ ! -f "${ENV_FILE}" ]]; then
  echo "❌ ERROR: .env file not found at ${ENV_FILE}"
  echo "   The bot will NOT start without environment variables."
  exit 1
fi

# ------------------------------------------------------------
# HARD FAIL if AutoFeed folder is missing
# ------------------------------------------------------------
if [[ ! -d "${AUTOFEED_DIR}" ]]; then
  echo "❌ ERROR: AutoFeed media folder not found at:"
  echo "   ${AUTOFEED_DIR}"
  echo "   Create it (and put images/gifs inside) before starting."
  exit 1
fi

# ------------------------------------------------------------
# HARD FAIL if SHARED MEDIA folder is missing
# ------------------------------------------------------------
if [[ ! -d "${MEDIA_DIR}" ]]; then
  echo "❌ ERROR: Shared media folder not found at:"
  echo "   ${MEDIA_DIR}"
  echo "   Create it before starting."
  exit 1
fi

# ------------------------------------------------------------
# Optional sanity check for Spotify vars
# ------------------------------------------------------------
if ! grep -q "^SPOTIFY_QUEUE_PLAYLIST_ID=" "${ENV_FILE}"; then
  echo "⚠️ WARNING: SPOTIFY_QUEUE_PLAYLIST_ID not found in .env"
  echo "   /queue will not work until this is set."
fi

# ------------------------------------------------------------
# Ensure persistent data folder exists
# ------------------------------------------------------------
mkdir -p "${DATA_DIR}"

echo "🛑 Stopping container (if running)..."
docker stop "${CONTAINER_NAME}" >/dev/null 2>&1 || true

echo "🧹 Removing container (if exists)..."
docker rm "${CONTAINER_NAME}" >/dev/null 2>&1 || true

echo "🔨 Building image..."
docker build -t "${IMAGE_NAME}" "${SCRIPT_DIR}"

echo "🚀 Starting container with .env loaded..."
docker run -d \
  --name "${CONTAINER_NAME}" \
  --restart unless-stopped \
  --env-file "${ENV_FILE}" \
  -e MEDIA_DIR=/app/media \
  -p ${PORT}:5000 \
  -v "${DATA_DIR}:/app/data" \
  -v "${MEDIA_DIR}:/app/media" \
  -v "${AUTOFEED_DIR}:${AUTOFEED_MOUNT}" \
  -v "${MERIDIAN_DATA_DIR}:/app/meridian-data:ro" \
  "${IMAGE_NAME}"

echo "✅ Vesper rebuilt and running."
echo "🌐 Overlay available at: http://<NAS-IP>:${PORT}/static/overlay.html"
echo "📦 Persistent data mounted: ${DATA_DIR}  ->  /app/data"
echo "🖼️ Shared media mounted: ${MEDIA_DIR}  ->  /app/media"
echo "🎞️ AutoFeed media mounted: ${AUTOFEED_DIR}  ->  ${AUTOFEED_MOUNT}"
echo "📊 Meridian data mounted: ${MERIDIAN_DATA_DIR}  ->  /app/meridian-data (read-only)"