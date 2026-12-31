# Orca, the screen reader of GNOME, with Firefox. See README.md.
FROM debian:trixie-slim
# The slim image leaves out translations, and Orca should speak Polish.
RUN rm -f /etc/dpkg/dpkg.cfg.d/docker \
 && apt-get update \
 && apt-get install -y --no-install-recommends \
      at-spi2-core dbus-x11 firefox-esr firefox-esr-l10n-pl fonts-dejavu-core \
      gsettings-desktop-schemas libglib2.0-bin locales openbox orca procps \
      python3-websockets speech-dispatcher xdotool xvfb \
 && sed -i 's/# pl_PL.UTF-8/pl_PL.UTF-8/' /etc/locale.gen \
 && locale-gen \
 && rm -rf /var/lib/apt/lists/*
ENV LANG=pl_PL.UTF-8 LANGUAGE=pl HOME=/root
COPY orca-customizations.py /root/.local/share/orca/orca-customizations.py
COPY start.sh reader.py scenarios.py run.py /reader/
WORKDIR /reader
ENTRYPOINT ["dbus-run-session", "--", "bash", "/reader/start.sh"]
CMD ["python3", "run.py"]
