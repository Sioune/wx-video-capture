# Third-party notices

This repository bundles a few third-party runtime artifacts so the macOS app
works without an Android SDK installation:

- **Android Debug Bridge (`bin/adb`)** from Android SDK Platform-Tools.
  Licensed under the Apache License, Version 2.0. The upstream notice is
  preserved at `bin/ADB-NOTICE.txt`.
- **scrcpy server (`bin/scrcpy-server`)**, version 5.1, from Genymobile/scrcpy.
  Licensed under the Apache License, Version 2.0. The license text is at
  `bin/scrcpy-LICENSE.txt`.

Python dependencies in `requirements.txt` (Flask, Pillow, numpy,
faster-whisper, send2trash) are installed by the user and remain under their
own licenses. Homebrew tools (ffmpeg, scrcpy) are also installed separately.

`bin/ocr`, `bin/windowlist` and their Swift sources in `tools/` are part of
this project.
