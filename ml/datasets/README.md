# Datasets (never commit raw data: `data/` is git-ignored)

```bash
python ml/datasets/download.py      # -> data/raw/   (PhysioNet via wfdb + UEA Epilepsy zip, ~0.6 GB)
python ml/datasets/convert.py       # -> data/segments/*.npz at the belt rates (ECG 250 Hz, IMU 100 Hz)
python ml/train.py --real           # training with the real segments spliced into belt episodes
python ml/evaluate.py --real        # test on held-out records
```

| Dataset | Used for | Rate | Licence (checked 4 Dec 2026) |
|---|---|---|---|
| MIT-BIH Arrhythmia DB (`mitdb`) | normal-sinus ECG chunks, VT episodes | 360 Hz, 48 × 30 min | Open Access, ODC-By 1.0 |
| MIT-BIH Normal Sinus Rhythm DB (`nsrdb`) | long normal ECG (false-alarm negatives) | 128 Hz, 18 subjects | Open Access, ODC-By 1.0 |
| MIT-BIH Malignant Ventricular Ectopy DB (`vfdb`) | VT, ventricular flutter/fibrillation, asystole (rhythm labels) | 250 Hz, 22 × 30 min | Open Access, ODC-By 1.0 |
| Creighton University VT DB (`cudb`) | VF onsets (`[` … `]` markers) | 250 Hz, 35 × 8.5 min | Open Access, ODC-By 1.0 |
| MIT-BIH Noise Stress Test DB (`nstdb`) | real electrode-motion (`em`) and muscle (`ma`) noise | 360 Hz | Open Access, ODC-By 1.0 |
| CEBS DB (`cebsdb`) | ECG + respiration + chest seismocardiogram (breathing check) | 5 kHz, 20 subjects | Open Access, ODC-By 1.0 |
| UEA "Epilepsy" (timeseriesclassification.com) | seizure-mimicking tri-axial accelerometer | **16 Hz**, 275 series, wrist | no licence stated: research use + cite |

How they are used: the chest IMU while driving does not exist in any public set, so every training/test
episode is a belt-format stream (`ml/synth.py`) whose ECG, ECG noise and seizure motion are replaced by real
segments when `--real` is given (`ml/datasets/real_sources.py`). ECG in mV is passed through the same AD8232 +
ESP32-ADC model as the synthetic signal, so the units are exactly the belt's. Train/test split: by record
(hash of the record id, 25 % test) and the UEA train/test files.

Limits to state in the paper: the Epilepsy data is wrist motion at 16 Hz (Nyquist 8 Hz) from healthy people
*mimicking* seizures; VFDB/CUDB rhythm labels are approximate; our own belt recordings (step 2) are the most
important negatives and must be added to the false-alarm test.

## Citations
- Moody GB, Mark RG. The impact of the MIT-BIH Arrhythmia Database. IEEE Eng Med Biol 20(3):45-50 (2001).
- Greenwald SD. Development and analysis of a ventricular fibrillation detector. MIT (1986) — `vfdb`.
- Nolle FM et al. CREI-GARD, a new concept in computerized arrhythmia monitoring systems. Computers in Cardiology 13:515-518 (1986) — `cudb`.
- Moody GB, Muldrow WE, Mark RG. A noise stress test for arrhythmia detectors. Computers in Cardiology 11:381-384 (1984) — `nstdb`.
- García-González MA et al. A comparison of heartbeat detectors for the seismocardiogram. Computing in Cardiology 40:461-464 (2013) — `cebsdb`.
- Goldberger AL et al. PhysioBank, PhysioToolkit, and PhysioNet. Circulation 101(23):e215-e220 (2000).
- Villar JR et al. Generalized models for the classification of abnormal movements in daily life and its applicability to epilepsy convulsion recognition. Int J Neural Systems 26(6) (2016) — UEA Epilepsy.
- Pan J, Tompkins WJ. A real-time QRS detection algorithm. IEEE Trans Biomed Eng 32(3):230-236 (1985).
- McSharry PE et al. A dynamical model for generating synthetic electrocardiogram signals. IEEE Trans Biomed Eng 50(3):289-294 (2003).
