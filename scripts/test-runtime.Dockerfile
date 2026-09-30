FROM odoo@sha256:144175ec0039d52daff1d79f7e51c9281ca3c98b96c830feb49d09764a9f5d7c
USER root
COPY chrome-package.sha256 /tmp/csa-chrome.expected
RUN apt-get update && apt-get install -y --no-install-recommends curl ca-certificates python3-websocket \
    && curl --fail --location https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb -o /tmp/csa-chrome.deb \
    && sha256sum --check /tmp/csa-chrome.expected \
    && mkdir -p /usr/local/share/csa-test \
    && sha256sum /tmp/csa-chrome.deb > /usr/local/share/csa-test/chrome-package.sha256 \
    && apt-get install -y --no-install-recommends /tmp/csa-chrome.deb \
    && rm /tmp/csa-chrome.deb && rm -rf /var/lib/apt/lists/*
ENV CHROME_BIN=/usr/bin/google-chrome
USER odoo
