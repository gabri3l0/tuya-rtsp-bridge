# Third-party notices and project provenance

## Tuya IPC Terminal

This Python project rebuilds the workflow of
[Tuya IPC Terminal by seydx](https://github.com/seydx/tuya-ipc-terminal), using
[Gabriel Soto's reference fork](https://github.com/gabri3l0/tuya-ipc-terminal).
The working reference is branch `fix/rtsp-audio`, commit
`a1bcf664a8277dbe3d375d823c1fe6255ea01049`.

The reference supplies Tuya protocol behavior, JSON compatibility, and the
working camera video/audio baseline. The original copyright and permission
notice are retained below and in this project's LICENSE.

Original license source:
[reference LICENSE at the baseline commit](https://github.com/gabri3l0/tuya-ipc-terminal/blob/a1bcf664a8277dbe3d375d823c1fe6255ea01049/LICENSE).

```text
MIT License

Copyright (c) 2025 seydx

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## go2rtc provenance in the Go reference

The Go reference includes files marked `(c) go2rtc` in its WebRTC, media,
logging, synchronization, and network helpers. This Python implementation uses
Python's standard-library logging and GStreamer; those Go helper files are not
bundled as runtime dependencies or directly translated at this checkpoint.

This notice records the upstream provenance. Preserve and verify applicable
notices if future migration steps adapt those helpers.

Project: [go2rtc by Alexey Khit](https://github.com/AlexxIT/go2rtc).
License source: [go2rtc LICENSE](https://github.com/AlexxIT/go2rtc/blob/master/LICENSE).

```text
MIT License

Copyright (c) 2022 Alexey Khit

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Separately installed dependencies

Click, HTTPX, qrcode, cryptography, Paho MQTT, PyGObject/Pycairo, GStreamer, and their dependencies retain their own
licenses. The MIT license for this project's Python code does not relicense
those packages. Python dependencies are resolved through uv; native media
libraries are installed separately with the system package manager.

This file records source provenance and retained notices. It does not claim
endorsement by Tuya, seydx, or go2rtc. This is an independent migration project.
