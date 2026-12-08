import time
import cv2
from sentech_mb83usb import SentechMB83USB

EXPOSURE_LINES = 400
GAIN = 50

with SentechMB83USB() as cam:
    cam.set_exposure_and_gain(exposure_lines=EXPOSURE_LINES, gain=GAIN)

    # 1. Warm up for 0.5s so pre-buffered frames don't inflate the FPS measurement
    warm_end = time.perf_counter() + 0.5
    while time.perf_counter() < warm_end:
        cam.read(timeout=0.1)

    # 2. Measure actual camera FPS over 3 seconds
    print("Measuring real camera FPS for 3 seconds...")
    t0 = time.perf_counter()
    warmup_frames = 0
    while time.perf_counter() - t0 < 3.0:
        ret, _ = cam.read()
        if ret:
            warmup_frames += 1

    measured_fps = round(warmup_frames / (time.perf_counter() - t0), 2)
    print(f"Measured FPS: {measured_fps} | USB Drops so far: {cam.dropped_frames}")

    # 2. Record pure grayscale video at the exact measured FPS
    out_name = f"driver_test_{time.strftime('%Y%m%d_%H%M%S')}.mp4"
    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
    writer = cv2.VideoWriter(out_name, fourcc, measured_fps, (cam.width, cam.height), isColor=False)

    print(f"Recording to {out_name} at {measured_fps} FPS... Press 'q' to stop.")
    rec_start = time.perf_counter()
    saved_frames = 0

    try:
        while True:
            ret, gray = cam.read()
            if not ret:
                continue

            writer.write(gray)
            saved_frames += 1

            # Show preview with live stats
            display = gray.copy()
            elapsed = time.perf_counter() - rec_start
            live_fps = saved_frames / elapsed if elapsed > 0 else 0.0
            cv2.putText(
                display,
                f"REC {elapsed:.1f}s | {live_fps:.1f} FPS | Drops: {cam.dropped_frames}",
                (15, 30),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.7,
                255,
                2,
            )
            cv2.imshow("Driver Recording Test", display)

            if cv2.waitKey(1) & 0xFF == ord("q"):
                break
    finally:
        total_time = time.perf_counter() - rec_start
        writer.release()
                # At the very end of test_record_only.py (inside finally: after writer.release()):
        actual_fps = round(saved_frames / total_time, 2) if total_time > 0 else measured_fps
        print(f"Done! Recorded {saved_frames} frames over {total_time:.1f}s (True Avg: {actual_fps} FPS).")

        cv2.destroyAllWindows()
        print(
            f"Done! Recorded {saved_frames} frames over {total_time:.1f}s "
            f"(Avg {saved_frames / total_time:.2f} FPS, Total USB Drops: {cam.dropped_frames})."
        )
