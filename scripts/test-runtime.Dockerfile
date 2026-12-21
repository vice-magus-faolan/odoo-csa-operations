FROM docker.io/library/odoo@sha256:144175ec0039d52daff1d79f7e51c9281ca3c98b96c830feb49d09764a9f5d7c
USER root
COPY scripts/chrome-package.sha256 /tmp/csa-chrome.expected
# Chrome for Testing serves a versioned artifact rather than the moving stable .deb.
RUN apt-get update && apt-get install -y --no-install-recommends \
      curl ca-certificates unzip python3-websocket fonts-liberation \
      libasound2t64 libatk1.0-0t64 libatk-bridge2.0-0t64 libatspi2.0-0t64 \
      libcups2t64 libdbus-1-3 libdrm2 libgbm1 libglib2.0-0t64 libgtk-3-0t64 \
      libnspr4 libnss3 libpango-1.0-0 libu2f-udev libvulkan1 libx11-6 \
      libxcb1 libxcomposite1 libxdamage1 libxext6 libxfixes3 libxrandr2 \
    && curl --fail --location --max-time 180 \
      https://storage.googleapis.com/chrome-for-testing-public/160.0.8195.19/linux64/chrome-linux64.zip \
      -o /tmp/chrome-linux64.zip \
    && sha256sum --check /tmp/csa-chrome.expected \
    && unzip -q /tmp/chrome-linux64.zip -d /opt \
    && ln -s /opt/chrome-linux64/chrome /usr/bin/google-chrome \
    && rm /tmp/chrome-linux64.zip /tmp/csa-chrome.expected \
    && rm -rf /var/lib/apt/lists/*
COPY addons/ /opt/csa/addons/
COPY baseline/addons/ /opt/csa/baseline/addons/
COPY scripts/test_discovery.py scripts/upgrade_fixture.py scripts/member_concurrency.py /opt/csa/scripts/
ENV CHROME_BIN=/usr/bin/google-chrome
USER odoo
