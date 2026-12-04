# The image screen plans run in (docs/screen-plans.md). Build it with:
#   toolforge images build --context images/desktop --tag toolforge-desktop:py312
# It stays on this machine: it is never pushed. It holds a virtual display, a minimal window manager, the accessibility bus and the
# programs listed in `toolforge.adapters.screen_plan.PROGRAMS`, and no terminal. The versions are whatever the Ubuntu 24.04
# archive serves on the day it is built; they are not pinned (docs/screen-plans.md says what that means).
FROM ubuntu:24.04

LABEL org.opencontainers.image.title="toolforge-desktop" \
      org.opencontainers.image.description="A virtual display, the accessibility bus and a few programs for ToolForge screen plans"

RUN apt-get update \
    && DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends \
        at-spi2-core \
        dbus \
        fonts-dejavu-core \
        galculator \
        gir1.2-atspi-2.0 \
        mousepad \
        openbox \
        python3 \
        python3-gi \
        xvfb \
    && rm -rf /var/lib/apt/lists/*

# A window manager with no key binding, no mouse binding and an empty menu.
COPY openbox.xml /etc/toolforge-desktop/openbox.xml

# The session bus wants a machine id, and the root file system is read-only at run time.
RUN dbus-uuidgen --ensure=/etc/machine-id && fc-cache -f

# Sandboxes start containers from this image as an unprivileged user with a read-only root filesystem and no network. Nothing here
# needs to be writable at run time, and the programs are started by the driver, never by the image.
ENV PYTHONDONTWRITEBYTECODE=1
