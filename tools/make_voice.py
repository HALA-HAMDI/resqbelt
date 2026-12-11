#!/usr/bin/env python3
"""Makes the voice messages of the in-car HMI (step 6b) for the microSD card of the MP3 module.

The card must hold a folder named MP3 with files 0001.mp3, 0002.mp3 ... (the numbers are used by the firmware,
rq_hmi.h HMI_SND_*). Ready-made files (robot voice, espeak-ng) are in hardware/sd_card/MP3/. To record your own
voice or use a nicer text-to-speech, keep the same numbers and texts.

  python tools/make_voice.py     (needs espeak-ng + ffmpeg; writes hardware/sd_card/MP3/*.mp3)
"""
import pathlib, shutil, subprocess, sys, tempfile

MESSAGES = {
    1: "Are you OK? Please press the OK button.",
    2: "Medical emergency. Hazard lights on. The car is stopping safely.",
    3: "The car has stopped. Emergency call sent. Help is on the way.",
    4: "Thank you. Monitoring continues.",
    5: "Connection lost. The car is stopping.",
    6: "System reset. Ready to drive.",
    7: "ResQBelt ready.",
}


def chime(tmp):
    """Two-tone 'ding-dong' before each message, so people look at the car."""
    out = tmp / "chime.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "sine=frequency=880:duration=0.18,afade=t=out:st=0.1:d=0.08",
                    "-f", "lavfi", "-i", "sine=frequency=660:duration=0.28,afade=t=out:st=0.15:d=0.13",
                    "-filter_complex", "[0][1]concat=n=2:v=0:a=1,aresample=22050", str(out)], check=True)
    return out


def main():
    if not shutil.which("espeak-ng") or not shutil.which("ffmpeg"):
        print("needs espeak-ng and ffmpeg - or simply copy the ready files from hardware/sd_card/MP3/"); return 1
    out = pathlib.Path(__file__).resolve().parent.parent / "hardware" / "sd_card" / "MP3"
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as t:
        tmp = pathlib.Path(t)
        ding = chime(tmp)
        for n, text in MESSAGES.items():
            wav = tmp / f"{n}.wav"
            subprocess.run(["espeak-ng", "-v", "en-us+f3", "-s", "140", "-a", "180", "-w", str(wav), text], check=True)
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(ding), "-i", str(wav), "-filter_complex",
                            "[0]aresample=22050[a];[1]aresample=22050,apad=pad_dur=0.3[b];[a][b]concat=n=2:v=0:a=1,loudnorm=I=-14",
                            "-ac", "1", "-ar", "22050", "-c:a", "libmp3lame", "-b:a", "64k", str(out / f"{n:04d}.mp3")], check=True)
            print(f"  {n:04d}.mp3  {text}")
    print(f"saved in {out}")


if __name__ == "__main__":
    sys.exit(main())
