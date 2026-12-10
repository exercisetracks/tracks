# SPDX-FileCopyrightText: 2026 Hawk Fugagli
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# The Connect IQ simulator, headless. The SDK, device definitions and fonts
# are not in the image: sim.sh mounts them read-only from ~/.Garmin, where the
# SDK Manager put them, so nothing Garmin's licence covers is copied anywhere.
#
# Ubuntu 22.04 because the 9.x simulator links webkit2gtk-4.0 and libsoup 2.4,
# which later releases no longer ship. Java is for monkeydo; ImageMagick takes
# the screenshots inside the container, where the X server is.
FROM ubuntu:22.04
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update && apt-get install -y --no-install-recommends \
      libgtk-3-0 libwebkit2gtk-4.0-37 libsoup2.4-1 libjavascriptcoregtk-4.0-18 \
      libusb-1.0-0 libsecret-1-0 libjpeg-turbo8 libxxf86vm1 libsm6 libxkbcommon0 \
      libudev1 libexpat1 libpng16-16 libfreetype6 libfontconfig1 \
      xvfb xdotool x11-utils imagemagick python3 python3-pil \
      fonts-dejavu-core ca-certificates curl dbus-x11 procps openjdk-17-jre-headless \
    && rm -rf /var/lib/apt/lists/*
# uid 1000 so files written to the mounted work directory belong to the
# person running it on a typical single-user machine.
RUN useradd -m -u 1000 sim
USER sim
RUN mkdir -p /home/sim/.Garmin/ConnectIQ
WORKDIR /home/sim
ENV DISPLAY=:99
CMD ["bash", "-c", "Xvfb :99 -screen 0 1280x900x24 -nolisten tcp >/tmp/xvfb.log 2>&1 & sleep 1; exec sleep infinity"]
