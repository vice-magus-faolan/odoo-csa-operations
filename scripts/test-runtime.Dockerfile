FROM odoo@sha256:144175ec0039d52daff1d79f7e51c9281ca3c98b96c830feb49d09764a9f5d7c
USER root
RUN apt-get update && apt-get install -y --no-install-recommends chromium python3-websocket \
    && rm -rf /var/lib/apt/lists/*
ENV CHROME_BIN=/usr/bin/chromium
USER odoo
