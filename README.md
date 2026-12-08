# sentech-mb83usb

High-speed, zero-drop asynchronous Python driver for legacy **Sensor Technology / Omron Sentech STC-MB83USB** USB 2.0 monochrome industrial cameras—built and verified on **macOS (Apple Silicon)**, with cross-platform `libusb1` support for **Linux (untested)**—with zero kernel modules, virtual machines, or legacy Windows `StCamD.dll` SDKs required.

## Why This Exists
Omron Sentech never released an official macOS driver for the USB 2.0 `STC-MB` series. Modeled after Sentech's official `stcam_dd` protocol, this library runs entirely in user space via `libusb1`'s asynchronous multi-URB transfer ring (`8 × 262,144`-byte queued buffers) to stream full `1024 × 768` 8-bit grayscale NumPy frames at **~29.15 FPS** with microsecond-accurate hardware completion timestamps.

## Platform Support
* **macOS (Apple Silicon):** Tested and verified (`~29.15 FPS`, zero dropped frames).
* **macOS (Intel) & Linux:** Expected to work via cross-platform `libusb1`, though currently untested on Linux hardware.

## Hardware Details
* **Camera Model:** Sentech `STC-MB83USB` (1/3" Sony ICX204AL CCD, 1024 × 768 Monochrome, ~29.15 FPS)
* **USB Manufacturer String:** `Sensor Technology`
* **Default USB IDs:** `VID = 0x1421`, `PID = 0x0310`
* **Endpoints:** Control Endpoint `0` (`0xC0` IN / `0x40` OUT), Bulk IN Endpoint `0x82`

## Installation

### 1. Install `libusb` (System Dependency)
**macOS (Homebrew):**
```bash
brew install libusb
```

**Ubuntu / Debian Linux (Untested):**
```bash
sudo apt update && sudo apt install -y libusb-1.0-0
```
*(Linux users will likely need to add a udev rule for `ATTRS{idVendor}=="1421"` to access the USB device without `sudo`.)*

### 2. Install the Python Package
Install directly from GitHub via `pip`:
```bash
pip install "git+https://github.com/Coldob/sentech-mb83usb"
```

Or clone the repository locally to run the examples:
```bash
git clone https://github.com/Coldob/sentech-mb83usb
cd sentech-mb83usb
pip install -e ".[examples]"
```

## Quick Start

```python
import cv2
from sentech_mb83usb import SentechMB83USB

with SentechMB83USB() as cam:
    # Lock exposure (1..65535 lines) and analog gain (0..1023)
    cam.set_exposure_and_gain(exposure_lines=400, gain=50)

    while True:
        ret, frame, timestamp = cam.read_with_timestamp()
        if ret:
            cv2.imshow("STC-MB83USB Live (~29.15 FPS)", frame)

        if cv2.waitKey(1) & 0xFF == ord("q"):
            break

cv2.destroyAllWindows()
```

## Features & API
* **Asynchronous Multi-URB Ring (`libusb1`):** Keeps 8 simultaneous `262,144`-byte (`512 × 512`) bulk transfers queued in `libusb`'s C event loop—eliminating inter-transfer gaps and achieving full **~29.15 FPS** hardware throughput at `1024 × 768`.
* **Hardware Completion Timestamps:** `cam.read_with_timestamp()` returns `(ret, frame, perf_counter_ts)` recorded inside the USB completion callback for accurate timing and computer-vision pipelines.
* **Full Vendor Register Controls:**
  * `cam.set_exposure_and_gain(exposure_lines=400, gain=50)` / `cam.get_exposure_and_gain()` (`0x21`)
  * `cam.set_clock_speed(fast=True)` — switch between `29.5 MHz` and `7.375 MHz` pixel clocks (`0x22`)
  * `cam.software_trigger()` — trigger single-frame exposures on demand (`0x30`)
  * `cam.reset_memory()` — flush the onboard camera FIFO buffer (`0x20`)
* **Context Manager Support:** Cleanly cancels active USB transfers and releases the interface on exit (`with SentechMB83USB() as cam:`).

## Examples
See [`examples/camera_benchmark.py`](examples/camera_benchmark.py) for a hardware verification and recording script that measures steady-state camera FPS, monitors USB packet drop telemetry (`cam.dropped_frames`), displays a live preview, and saves a real-time grayscale `.mp4` test recording.

## Adapting to Other Sentech USB 2.0 Cameras
Related USB 2.0 models (such as the `STC-MB33USB` or `STC-MC83USB`) share the same protocol. Pass your device's `idProduct` when initializing:
```python
cam = SentechMB83USB(vid=0x1421, pid=0x0310)
```
For color Bayer models (`STC-MC` series), convert the returned 2D array with `cv2.cvtColor(frame, cv2.COLOR_BAYER_BG2BGR)`.

## License
This project is dedicated to the public domain under [The Unlicense](https://unlicense.org).
