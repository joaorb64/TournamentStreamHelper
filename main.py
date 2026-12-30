#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import sys

# Under Wayland, GNOME draws no title bar for Qt and only shows the icon of apps that install a
# menu entry. Through XWayland it does both. Must be set before src creates the application.
if sys.platform.startswith("linux"):
    os.environ.setdefault("QT_QPA_PLATFORM", "xcb;wayland")

import src
import multiprocessing
import signal
import asyncio
from qasync import QEventLoop
os.environ["QT_API"] = "PyQt6"


if __name__ == '__main__':
    # Pyinstaller fix
    multiprocessing.freeze_support()

    try:
        loop = QEventLoop(src.App)
        asyncio.set_event_loop(loop)
        window = src.Window(loop)
        try:
            loop.add_signal_handler(signal.SIGINT, lambda: window.close())
            loop.add_signal_handler(signal.SIGTERM, lambda: window.close())
        except NotImplementedError:  # windows...
            pass

        # To run synchronously, you would do something like the following:
        # sys.exit(src.App.exec())

        # Since this is a QEventLoop, afaik it will run App.exec() in the background.
        with loop:
            loop.run_forever()

    except asyncio.exceptions.CancelledError:
        sys.exit(255)
    except RuntimeError:
        sys.exit(255)

