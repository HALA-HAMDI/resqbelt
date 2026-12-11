# ml — signal processing, data, model, evaluation

| File | What |
|---|---|
| `features.py` | **shared with the live ECU**: streaming filters (ECG 0.5-40 Hz + 50 Hz notch, Pan-Tompkins 5-15 Hz, EMG > 40 Hz, IMU gravity 0.7 Hz), R-peaks (+ a ventricular-complex detector for wide VT/VF), HR, RR CV, RMSSD, pause timer, QRS width, beat consistency, ECG spectrum / isoelectric fraction, EMG power, IMU motion + 2-7 Hz rhythm + autocorrelation + burst duration, breathing from IMU (acc or gyro, 32 s) and EDR, posture tilt. 34 features (`FEATURE_NAMES`). |
| `synth.py` | belt-format signal model (exact units: ADC counts, 8192 LSB/g, 65.5 LSB/°/s) with events: normal, talk, stress, laugh, cough, bump, belt_adjust, rough_road, seizure, pause, vt, vf, leads_off, flatline, saturation, packet_loss, imu_error |
| `dataset.py` | episodes per simulated driver → feature rows every 300 ms with labels; subject-wise split |
| `datasets/` | `download.py`, `convert.py`, `real_sources.py` (real PhysioNet / UEA segments into the episodes), README with licences + citations |
| `train.py` | gradient boosting (used) + random forest (comparison) → `models/` |
| `evaluate.py` | every table and figure → `results/` |

```bash
python ml/train.py                 # ~5 min on 2 cores (synthetic drivers)
python ml/evaluate.py              # ~25 min; --quick for a smoke run
# with real data (needs internet once):
python ml/datasets/download.py && python ml/datasets/convert.py
python ml/train.py --real && python ml/evaluate.py --real
```

Model: `models/medical_model.joblib` = dict(model, features, classes, version); `models/model_card.json` is the
readable card. The ECU refuses a model whose feature list does not match `features.py`.

**Important for the paper:** results without `--real` are on simulated signals and are optimistic. Report them as
"simulation", and report the `--real` run and the own-belt recordings (step 2) as the realistic numbers.
