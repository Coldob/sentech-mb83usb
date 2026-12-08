import struct
import time
import threading
import queue
from typing import Optional, Tuple
import usb1
import numpy as np


class SentechMB83USB:
    """
    V2 Asynchronous Multi-URB Python Driver for Sensor Technology / Omron Sentech
    STC-MB83USB cameras (modeled after Sentech's Linux stcam_dd driver).
    """

    # Vendor Control Request Types
    REQ_TYPE_IN = 0xC0
    REQ_TYPE_OUT = 0x40

    # Vendor Commands (from stcam_dd_cam_def.h)
    REQ_CAMERA_INFO = 0x11
    REQ_PICTURE_SIZE = 0x12
    REQ_PIXEL_BYTE = 0x13
    REQ_MEMORY_RESET = 0x20
    REQ_SHUTTER_GAIN = 0x21
    REQ_CLOCK = 0x22
    REQ_SOFTWARE_TRIGGER = 0x30
    REQ_FPGA = 0x80

    # Bulk Streaming Constants (from stcam_dd_usb.h)
    BULK_IN_EP = 0x82
    USB_HEADER_SIZE = 64
    TRANSFER_SIZE = 512 * 512  # 262,144 bytes (STC_USB_BULK_DATASIZE)
    NUM_TRANSFERS = 8          # Multi-URB async ring size

    def __init__(self, vid: int = 0x1421, pid: int = 0x0310, queue_size: int = 4, shift_x: int = -64):
        self._ctx = usb1.USBContext()
        self._ctx.open()
        self._handle = self._ctx.openByVendorIDAndProductID(vid, pid, skip_on_error=True)
        if self._handle is None:
            self._ctx.close()
            raise RuntimeError(f"Sensor Technology camera ({hex(vid)}:{hex(pid)}) not found.")
        try:
            self._handle.setAutoDetachKernelDriver(True)
        except usb1.USBError:
            pass  # Not supported or not needed on macOS
        self._handle.claimInterface(0)
        self.shift_x = shift_x

        # 1. Read Camera Info (0x11) for hardware clock capabilities
        cam_info = self._handle.controlRead(self.REQ_TYPE_IN, self.REQ_CAMERA_INFO, 0, 0, 0x40, timeout=2000)
        self.fast_clock, self.slow_clock, self.std_clock = struct.unpack_from("<III", cam_info, 28)

        # 2. Read Active Picture Size (0x12) -> 1024 x 768
        pic_size = self._handle.controlRead(self.REQ_TYPE_IN, self.REQ_PICTURE_SIZE, 0, 0, 0x40, timeout=2000)
        self.width, self.height = struct.unpack_from("<II", pic_size, 6)
        self.frame_bytes = self.width * self.height

        # 3. Cache Shutter/Gain (0x21) and Clock (0x22) register blocks
        self._sg_buf = bytearray(
            self._handle.controlRead(self.REQ_TYPE_IN, self.REQ_SHUTTER_GAIN, 0, 0, 0x40, timeout=2000)
        )
        self._clk_buf = bytearray(
            self._handle.controlRead(self.REQ_TYPE_IN, self.REQ_CLOCK, 0, 0, 0x0A, timeout=2000)
        )

        # Telemetry & Async Queue
        self.frame_count = 0
        self.dropped_frames = 0
        self._queue: queue.Queue[Tuple[np.ndarray, float]] = queue.Queue(maxsize=queue_size)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._async_usb_loop, daemon=True)
        self._thread.start()

    def _async_usb_loop(self) -> None:
        self._handle.clearHalt(self.BULK_IN_EP)

        buf = bytearray(self.frame_bytes)
        view = memoryview(buf)
        offset = 0
        synced = False

        def on_transfer_complete(transfer: usb1.USBTransfer) -> None:
            nonlocal offset, synced
            status = transfer.getStatus()

            if status == usb1.TRANSFER_COMPLETED:
                data = transfer.getBuffer()[: transfer.getActualLength()]
                n = len(data)

                if n == self.USB_HEADER_SIZE:
                    if synced:
                        if offset == self.frame_bytes:
                            ts = time.perf_counter()
                            raw = np.frombuffer(view, dtype=np.uint8).reshape((self.height, self.width))
                            frame = np.roll(raw, self.shift_x, axis=1) if self.shift_x != 0 else raw.copy()

                            self.frame_count += 1
                            if self._queue.full():
                                try:
                                    self._queue.get_nowait()
                                except queue.Empty:
                                    pass
                            self._queue.put_nowait((frame, ts))
                        elif offset > 0:
                            self.dropped_frames += 1

                    offset = 0
                    synced = True

                elif synced and n > 0:
                    if offset + n <= self.frame_bytes:
                        view[offset : offset + n] = data
                        offset += n
                    else:
                        self.dropped_frames += 1
                        synced = False
                        offset = 0

            elif status not in (usb1.TRANSFER_TIMED_OUT, usb1.TRANSFER_CANCELLED):
                synced = False
                offset = 0

            # Immediately re-submit URB to C libusb loop so hardware ring stays full
            if not self._stop_event.is_set():
                try:
                    transfer.submit()
                except usb1.USBError:
                    pass

        transfers = []
        for _ in range(self.NUM_TRANSFERS):
            xfer = self._handle.getTransfer()
            xfer.setBulk(self.BULK_IN_EP, self.TRANSFER_SIZE, callback=on_transfer_complete, timeout=1000)
            xfer.submit()
            transfers.append(xfer)

        try:
            while not self._stop_event.is_set():
                self._ctx.handleEventsTimeout(0.05)
        finally:
            for xfer in transfers:
                try:
                    xfer.cancel()
                except usb1.USBError:
                    pass
            for _ in range(5):
                self._ctx.handleEventsTimeout(0.01)

    def read(self, timeout: float = 1.0) -> Tuple[bool, Optional[np.ndarray]]:
        """OpenCV-compatible read() returning (True, frame) or (False, None)."""
        ret, frame, _ = self.read_with_timestamp(timeout=timeout)
        return ret, frame

    def read_with_timestamp(self, timeout: float = 1.0) -> Tuple[bool, Optional[np.ndarray], float]:
        """Return (True, frame, perf_counter_timestamp) captured at exact USB frame completion."""
        try:
            frame, ts = self._queue.get(timeout=timeout)
            return True, frame, ts
        except queue.Empty:
            return False, None, 0.0

    def set_exposure_and_gain(
        self, exposure_lines: Optional[int] = None, gain: Optional[int] = None
    ) -> None:
        """Set sensor exposure (1..65535 lines) and analog gain (0..1023) via request 0x21."""
        if exposure_lines is not None:
            struct.pack_into("<H", self._sg_buf, 2, max(1, min(65535, int(exposure_lines))))
        if gain is not None:
            struct.pack_into("<H", self._sg_buf, 6, max(0, min(1023, int(gain))))
        self._handle.controlWrite(self.REQ_TYPE_OUT, self.REQ_SHUTTER_GAIN, 0, 0, self._sg_buf, timeout=2000)

    def get_exposure_and_gain(self) -> Tuple[int, int]:
        """Read current (exposure_lines, gain) from camera registers."""
        self._sg_buf = bytearray(
            self._handle.controlRead(self.REQ_TYPE_IN, self.REQ_SHUTTER_GAIN, 0, 0, 0x40, timeout=2000)
        )
        exp = struct.unpack_from("<H", self._sg_buf, 2)[0]
        gain = struct.unpack_from("<H", self._sg_buf, 6)[0]
        return exp, gain

    def set_clock_speed(self, fast: bool = True) -> None:
        """Switch pixel clock between Fast (29.5 MHz) and Slow (7.375 MHz) via request 0x22."""
        target_speed = self.fast_clock if fast else self.slow_clock
        mode = 0 if fast else 1
        struct.pack_into("<II", self._clk_buf, 2, mode, target_speed)
        self._handle.controlWrite(self.REQ_TYPE_OUT, self.REQ_CLOCK, 0, 0, self._clk_buf, timeout=2000)

    def software_trigger(self) -> None:
        """Fire a single software trigger exposure pulse via request 0x30."""
        self._handle.controlWrite(self.REQ_TYPE_OUT, self.REQ_SOFTWARE_TRIGGER, 0, 0, b"", timeout=2000)

    def reset_memory(self) -> None:
        """Flush onboard camera FIFO memory via request 0x20."""
        self._handle.controlWrite(self.REQ_TYPE_OUT, self.REQ_MEMORY_RESET, 0, 0, b"", timeout=2000)

    def release(self) -> None:
        """Cancel async USB URBs, stop event loop, and release USB interface."""
        self._stop_event.set()
        self._thread.join(timeout=2.0)
        try:
            self._handle.releaseInterface(0)
            self._handle.close()
        finally:
            self._ctx.close()

    def __enter__(self) -> "SentechMB83USB":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.release()
