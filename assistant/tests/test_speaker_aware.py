"""The microphone hears the speakers; speaker_aware.py takes what they play out of what it hears and keeps his voice.
Synthetic: a loud "video" reaches the microphone through a delayed, smeared path; he speaks over it later.
Run: .venv/bin/python tests/test_speaker_aware.py"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import speaker_aware as sa  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("PASS " if ok else "FAIL ") + name)
    fails += not ok


rng = np.random.default_rng(3)
R = 16000
n = R * 10
t = np.arange(n) / R
video = (rng.normal(size=n) * 2500 * (0.5 + 0.5 * np.sin(2 * np.pi * 2.3 * t) ** 2)).astype(np.float32)   # talking, bursty
path = np.zeros(2000, dtype=np.float32)
path[400], path[700], path[1300] = 0.45, 0.25, 0.10                                                     # 25 ms, 44 ms, 81 ms
echo = np.convolve(video, path)[:n]
voice = np.zeros(n, dtype=np.float32)
voice[R * 7:] = (3000 * np.sin(2 * np.pi * 180 * t[R * 7:]) * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t[R * 7:]))
                 + 1500 * np.sin(2 * np.pi * 540 * t[R * 7:]))                                          # his voice, from 7 s on
mic = echo + voice + rng.normal(size=n) * 60
rms = lambda a: float(np.sqrt(np.mean(a ** 2)))                                                        # noqa: E731

aec = sa.EchoCanceller()
out = np.zeros(n, dtype=np.float32)
for i in range(0, n - sa.BLOCK + 1, sa.BLOCK):
    out[i:i + sa.BLOCK] = aec.process_block(mic[i:i + sa.BLOCK], video[i:i + sa.BLOCK])
early, late = slice(R * 1, R * 3), slice(R * 4, R * 6)
check("the first seconds are partly cleaned already", rms(out[early]) < 0.6 * rms(mic[early]))
check("then the sound from the speakers is mostly gone (> 14 dB)", rms(out[late]) < 0.2 * rms(mic[late]))
v = slice(R * 8, R * 10)
resid_echo = out[v] - voice[v]
check("his voice survives talking over the video", np.corrcoef(out[v], voice[v])[0, 1] > 0.9 and rms(out[v]) > 0.7 * rms(voice[v]))
check("and what is left of the video under him is small", rms(resid_echo) < 0.5 * rms(voice[v]))

# nothing playing: the microphone is returned untouched
quiet = np.zeros(sa.BLOCK, dtype=np.float32)
d = rng.normal(size=sa.BLOCK).astype(np.float32) * 500
check("nothing playing: untouched", np.array_equal(sa.EchoCanceller().process_block(d, quiet), d))

# the wrapper keeps the sample count and never loses the microphone
w = sa.SpeakerAware(enabled=True)
raw = (rng.normal(size=1280) * 500).astype(np.int16).tobytes()
check("no tap running: audio passes through unchanged", w.feed(raw) == raw)
w2 = sa.SpeakerAware(enabled=False)
check("disabled: unchanged", w2.feed(raw) == raw)


class FakeTap:
    proc = object()

    def __init__(self):
        self.n = 0

    def take(self, k):
        return np.zeros(k, dtype=np.int16)


w3 = sa.SpeakerAware(enabled=True)
w3.tap = FakeTap()
got = 0
sent = 0
for _ in range(40):
    chunk = (rng.normal(size=640) * 500).astype(np.int16).tobytes()
    sent += 640
    got += len(w3.feed(chunk))
check("every sample comes back (less one pending block)", sent - got < sa.BLOCK * 2)
print("ALL PASSED" if not fails else f"{fails} FAILED")
sys.exit(1 if fails else 0)
