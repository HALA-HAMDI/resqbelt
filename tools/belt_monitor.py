#!/usr/bin/env python3
"""Step 2: live view + recording of the belt (ESP32 + AD8232 ECG + MPU9250 IMU) over encrypted BLE.

  python tools/belt_monitor.py                              live plots (ECG, motion, breathing) + link statistics
  python tools/belt_monitor.py --record data/rec/talk1.npz --label talking --duration 60
                                                            (--duration counts from the first received packet)
  python tools/belt_monitor.py --no-plot                    text only
  python tools/belt_monitor.py --fake                       no hardware: simulated belt, same decrypt path

ECG raw range: the AD8232 output must stay inside the ADC range (0-4095). 'at rail' > 0 means R tops or movement
push it to 0 or 4095 (clipped): move the electrodes closer together to get a smaller ECG (aim: R tops below ~3700).

Labels for the AI dataset (step 4): quiet, talking, laughing, coughing, bumps, belt_adjust, steering, leads_off ...
Start every recording with ~10 s of sitting still (the AI locks onto the heartbeat first), then check it with
  python tools/belt_report.py data/rec/*.npz
"""
import argparse, asyncio, collections, sys, threading, time, pathlib
import numpy as np
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))
from common import protocol as P
from common.keys import belt_key
from common.belt_link import BeltStats, BeltLink
from common.belt_crypto import BeltSample, seal

FS_ECG, FS_IMU = P.BLE_ECG_RATE_HZ, P.BLE_IMU_RATE_HZ
WIN_S = 8


class Store:
    """Thread-safe ring buffers for the plots + optional full recording."""
    def __init__(self, record):
        self.lock = threading.Lock()
        self.ecg = collections.deque(maxlen=FS_ECG * WIN_S)
        self.imu = collections.deque(maxlen=FS_IMU * 40)          # 40 s for the breathing rate
        self.flags = 0
        self.record = record
        self.first_t = None                                       # wall time of the first sample (duration starts here)
        self.rec = {"ecg": [], "ecg_t": [], "imu": [], "imu_t": [], "seq": [], "flags": []}

    def add(self, s: BeltSample):
        with self.lock:
            if self.first_t is None: self.first_t = time.time()
            self.ecg.extend(s.ecg); self.imu.extend(s.imu); self.flags = s.flags
            if self.record:
                r = self.rec
                r["ecg"] += s.ecg; r["ecg_t"] += [s.t_ms + i * 1000 // FS_ECG for i in range(len(s.ecg))]
                r["imu"] += s.imu; r["imu_t"] += [s.t_ms + i * 1000 // FS_IMU for i in range(len(s.imu))]
                r["seq"].append(s.seq); r["flags"].append(s.flags)

    def save(self, path, label):
        with self.lock:
            r = self.rec
            pathlib.Path(path).parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(path, ecg=np.array(r["ecg"], np.int16), ecg_t_ms=np.array(r["ecg_t"], np.uint32),
                                imu=np.array(r["imu"], np.int16).reshape(-1, 6), imu_t_ms=np.array(r["imu_t"], np.uint32),
                                seq=np.array(r["seq"], np.uint32), flags=np.array(r["flags"], np.uint8), label=label,
                                fs_ecg=FS_ECG, fs_imu=FS_IMU, accel_lsb_per_g=P.IMU_ACCEL_LSB_PER_G, gyro_lsb_per_dps=P.IMU_GYRO_LSB_PER_DPS,
                                units="ecg: ESP32 12-bit ADC counts from AD8232; imu: ax,ay,az,gx,gy,gz raw (see protocol.yaml)")
        return len(r["ecg"]) / FS_ECG


# ---------------------------------------------------------------- quick estimates for the display (the real DSP is step 4)
def ecg_filtered(x):
    from scipy.signal import butter, sosfiltfilt, iirnotch, filtfilt
    if len(x) < FS_ECG * 2: return np.asarray(x, float) - np.mean(x) if len(x) else np.zeros(0)
    y = sosfiltfilt(butter(2, [0.5, 40], btype="band", fs=FS_ECG, output="sos"), np.asarray(x, float))
    b, a = iirnotch(50, 30, FS_ECG)
    return filtfilt(b, a, y)


def heart_rate(y):
    """Very light Pan-Tompkins-like R-peak finder, polarity independent. Returns (bpm or None, peak indices)."""
    from scipy.signal import find_peaks
    if len(y) < FS_ECG * 3: return None, []
    e = np.convolve(np.diff(y) ** 2, np.ones(int(0.12 * FS_ECG)) / (0.12 * FS_ECG), mode="same")
    pk, _ = find_peaks(e, distance=int(0.33 * FS_ECG), height=0.3 * np.percentile(e, 99))
    if len(pk) < 3: return None, pk
    rr = np.diff(pk) / FS_ECG
    return 60.0 / np.median(rr), pk


def breathing(imu):
    """Breathing curve + rate from the chest-motion axis with the largest slow variation (0.1-0.5 Hz)."""
    from scipy.signal import butter, sosfiltfilt, find_peaks
    a = np.asarray(imu, float)[:, :3] / P.IMU_ACCEL_LSB_PER_G if len(imu) else np.zeros((0, 3))
    if len(a) < FS_IMU * 10: return np.zeros(len(a)), None
    sl = sosfiltfilt(butter(2, [0.1, 0.5], btype="band", fs=FS_IMU, output="sos"), a, axis=0)
    b = sl[:, np.argmax(sl.std(axis=0))]
    pk, _ = find_peaks(b, distance=int(1.5 * FS_IMU), prominence=0.3 * b.std())
    return b, (60.0 * (len(pk) - 1) / ((pk[-1] - pk[0]) / FS_IMU) if len(pk) >= 3 else None)


# ---------------------------------------------------------------- fake belt (no hardware): same seal/decrypt path
async def fake_belt(stats: BeltStats, store: Store, key: bytes, stop):
    seq, t0 = (7 << 20), int(time.time() * 1000) & 0xFFFFFFFF
    k, rng = 0, np.random.default_rng(1)
    while not stop.is_set():
        t = np.arange(25) / FS_ECG + k * 0.1
        ph = (t * 72 / 60) % 1.0                                         # 72 bpm synthetic ECG
        ecg = 2048 + 600 * np.exp(-((ph - 0.3) / 0.012) ** 2) - 80 * np.exp(-((ph - 0.33) / 0.01) ** 2) + 120 * np.exp(-((ph - 0.55) / 0.04) ** 2)
        ecg += rng.normal(0, 8, 25)
        ti = np.arange(10) / FS_IMU + k * 0.1
        az = P.IMU_ACCEL_LSB_PER_G * (1 + 0.01 * np.sin(2 * np.pi * 0.25 * ti)) + rng.normal(0, 20, 10)   # 15 breaths/min
        imu = [[int(rng.normal(0, 30)), int(rng.normal(0, 30)), int(z), 0, 0, 0] for z in az]
        pkt = seal(key, BeltSample(P.NodeId.BELT, seq, (t0 + 100 * k) & 0xFFFFFFFF, [int(v) for v in ecg], imu, 0))
        s = stats.feed(pkt)
        if s: store.add(s)
        seq += 1; k += 1
        await asyncio.sleep(0.1)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--record", help="save everything to this .npz file on exit")
    ap.add_argument("--label", default="unlabelled", help="what the wearer is doing (stored in the file)")
    ap.add_argument("--duration", type=float, help="stop after N seconds")
    ap.add_argument("--no-plot", action="store_true")
    ap.add_argument("--address", help="connect to this BLE address instead of scanning by name")
    ap.add_argument("--fake", action="store_true", help="simulated belt (no hardware)")
    a = ap.parse_args()

    key = belt_key()
    stats, store, stop = BeltStats(key), Store(bool(a.record)), threading.Event()
    status = {"msg": "starting"}

    def ble_thread():
        loop = asyncio.new_event_loop()
        if a.fake:
            loop.run_until_complete(fake_belt(stats, store, key, stop))
        else:
            link = BeltLink(stats, on_sample=store.add, on_status=lambda m: (status.update(msg=m), print("  [belt]", m)), address=a.address)
            async def runner():
                task = asyncio.ensure_future(link.run())
                while not stop.is_set(): await asyncio.sleep(0.2)
                link.running = False; task.cancel()
            try: loop.run_until_complete(runner())
            except asyncio.CancelledError: pass
    threading.Thread(target=ble_thread, daemon=True).start()

    def summary():
        with store.lock:
            ecg, imu, flags = list(store.ecg), list(store.imu), store.flags
        y = ecg_filtered(ecg); hr, pk = heart_rate(y); br, rr = breathing(imu)
        link = "LOST" if stats.link_lost() else f"{stats.rate()} pk/s"
        txt = (f"link {link} | ok {stats.received} lost {stats.lost} rejected {stats.rejected} | "
               f"leads {'OFF' if flags & P.BleFlag.LEADS_OFF else 'on'} | IMU {'ERROR' if flags & P.BleFlag.IMU_ERROR else 'ok'} | "
               f"HR {f'{hr:.0f}' if hr else '--'} bpm | breathing {f'{rr:.0f}' if rr else '--'} /min"
               + (f" | ECG raw {min(ecg)}-{max(ecg)}, at rail {100 * np.mean([(v <= 3 or v >= 4092) for v in ecg]):.1f}%" if ecg else ""))
        return txt, ecg, y, pk, imu, br

    def finished():
        # --duration counts from the first belt sample, not from the start of the BLE scan/connection
        return bool(a.duration) and store.first_t is not None and time.time() - store.first_t >= a.duration

    try:
        if a.no_plot:
            while not finished():
                time.sleep(1.0); print(" ", summary()[0], flush=True)
        else:
            import matplotlib.pyplot as plt
            from matplotlib.animation import FuncAnimation
            fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(11, 7.5))
            fig.canvas.manager.set_window_title("ResQBelt - belt monitor")
            l_ecg, = ax1.plot([], [], lw=1, color="#d62728"); l_pk, = ax1.plot([], [], "o", ms=4, color="k")
            l_ax, = ax2.plot([], [], lw=1, label="x"); l_ay, = ax2.plot([], [], lw=1, label="y"); l_az, = ax2.plot([], [], lw=1, label="z")
            l_br, = ax3.plot([], [], lw=1.5, color="#1f77b4")
            ax1.set_ylabel("ECG (filtered, ADC counts)"); ax2.set_ylabel("acceleration (g)"); ax2.legend(loc="upper right", fontsize=8)
            ax3.set_ylabel("breathing (chest motion, g)"); ax3.set_xlabel("time (s)")

            def update(_):
                txt, ecg, y, pk, imu, br = summary()
                fig.suptitle(txt + ("   [REC " + a.label + "]" if a.record else ""), fontsize=9)
                n = len(y); t = np.arange(n) / FS_ECG
                l_ecg.set_data(t, y); l_pk.set_data(t[pk[pk < n]] if len(pk) else [], y[pk[pk < n]] if len(pk) else [])
                ax1.set_xlim(0, WIN_S); ax1.relim(); ax1.autoscale_view(scalex=False)
                im = np.asarray(imu[-FS_IMU * WIN_S:], float) / P.IMU_ACCEL_LSB_PER_G if imu else np.zeros((0, 6))
                ti = np.arange(len(im)) / FS_IMU
                for line, k in ((l_ax, 0), (l_ay, 1), (l_az, 2)): line.set_data(ti, im[:, k] if len(im) else [])
                ax2.set_xlim(0, WIN_S); ax2.relim(); ax2.autoscale_view(scalex=False)
                l_br.set_data(np.arange(len(br)) / FS_IMU, br); ax3.set_xlim(0, 40); ax3.relim(); ax3.autoscale_view(scalex=False)
                if finished(): plt.close(fig)
                return l_ecg, l_pk, l_ax, l_ay, l_az, l_br
            _anim = FuncAnimation(fig, update, interval=200, cache_frame_data=False)
            plt.tight_layout(); plt.show()
    except KeyboardInterrupt:
        pass
    stop.set()
    print(" ", summary()[0])
    if a.record:
        secs = store.save(a.record, a.label)
        print(f"  saved {secs:.1f} s of data to {a.record} (label '{a.label}')")


if __name__ == "__main__":
    main()
