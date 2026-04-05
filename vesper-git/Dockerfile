FROM python:3.12-slim

WORKDIR /app

# Install system deps:
# - ffmpeg (your existing requirement)
# - fonts-noto-color-emoji (emoji rendering)
# - fontconfig (so fc-list / font discovery works reliably)
RUN apt-get update \
  && apt-get install -y --no-install-recommends \
       ffmpeg \
       fonts-noto-color-emoji \
       fontconfig \
  && rm -rf /var/lib/apt/lists/*

COPY . .
RUN pip install --no-cache-dir -r requirements.txt

CMD ["python", "bot.py"]