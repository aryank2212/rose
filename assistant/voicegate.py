"""Only your voice reaches ROSE: who is speaking, and whether it is music, is checked before anything is sent.

Every utterance the microphone picks up is held back for a moment while it is checked (the turn-taker already holds a
new sound until it is sure it is speech, so this costs no extra wait in the usual case):

  - Music: with a song or a video playing on the speakers, a sound that is more music than voice is dropped.
  - Speaker: once ROSE has learned your voice ("learn my voice": about 20 seconds of you talking), an utterance
    that doesn't sound like you is dropped: the TV, someone else in the room, a singer. Nothing of it is sent.

The voiceprint is a small file on this PC (~/.local/share/rose/voiceprint.npz); it never leaves it. When ROSE drops
something of yours by mistake, "that was me" teaches it that sample too. "Stop checking my voice" turns the check off.

The voice is described by its spectrum (MFCC statistics: the shape of the vocal tract, over many short frames).
With a speaker-embedding model at ~/.local/share/rose/models/speaker.onnx (WeSpeaker/3D-Speaker style: 80-band
log-mel in, one vector out) that is used instead, and tells voices apart much better.
"""
import json
import logging
import os
import threading
import time
from pathlib import Path

import numpy as np

import config

log = logging.getLogger("rose.voicegate")
RATE = 16000
PRINT = Path(os.environ.get("ROSE_VOICEPRINT") or config.DATA_DIR / "voiceprint.npz")
MODEL = Path(os.environ.get("ROSE_SPEAKER_MODEL") or config.DATA_DIR / "models" / "speaker.onnx")
MIN_CHECK_S = 0.7             # voiced audio needed to judge a speaker
ENROLL_TARGET_S = 18.0        # voiced audio collected to learn a voice
ENROLL_MAX_S = 60.0           # an enrolment that didn't get enough audio in this long stops
MUSIC_LIMIT = 0.62            # music-likeness above which a sound is music (only while media plays)
# It keeps learning him: a turn that is clearly his (well above the line, long enough, nothing playing) is added now and
# then, so a new mic or a cold doesn't lock him out. His enrolment samples always stay; only the newer ones roll.
REINFORCE_MARGIN = 0.08
REINFORCE_MIN_S = 2.0
REINFORCE_EVERY_S = 600
KEEP_ENROLLED = 20
MAX_SAMPLES = 60
N_FFT, HOP, WIN, N_MELS, N_MFCC = 512, 160, 400, 40, 20


# ---- features ------------------------------------------------------------------------------------------------
def _pcm(pcm) -> np.ndarray:
    if isinstance(pcm, np.ndarray):
        return pcm.astype(np.float32)
    return np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768


def _mel_bank(n_mels: int) -> np.ndarray:
    def hz2mel(f):
        return 2595 * np.log10(1 + f / 700)

    def mel2hz(m):
        return 700 * (10 ** (m / 2595) - 1)
    pts = mel2hz(np.linspace(hz2mel(60), hz2mel(7600), n_mels + 2))
    bins = np.floor((N_FFT + 1) * pts / RATE).astype(int)
    fb = np.zeros((n_mels, N_FFT // 2 + 1), dtype=np.float32)
    for i in range(n_mels):
        a, b, c = bins[i], bins[i + 1], bins[i + 2]
        for k in range(a, b):
            fb[i, k] = (k - a) / max(1, b - a)
        for k in range(b, c):
            fb[i, k] = (c - k) / max(1, c - b)
    return fb


_BANKS: dict[int, np.ndarray] = {}
_DCT = None


def _frames(x: np.ndarray) -> np.ndarray:
    if len(x) < WIN:
        return np.zeros((0, WIN), dtype=np.float32)
    n = 1 + (len(x) - WIN) // HOP
    idx = np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]
    x = np.append(x[0], x[1:] - 0.97 * x[:-1])               # pre-emphasis
    return x[idx] * np.hamming(WIN).astype(np.float32)


def logmel(x: np.ndarray, n_mels: int = N_MELS) -> tuple[np.ndarray, np.ndarray]:
    """(log-mel energies per frame, frame energy in dB)."""
    fr = _frames(x)
    if not len(fr):
        return np.zeros((0, n_mels), dtype=np.float32), np.zeros(0, dtype=np.float32)
    spec = np.abs(np.fft.rfft(fr, N_FFT)) ** 2
    bank = _BANKS.get(n_mels)
    if bank is None:
        bank = _BANKS[n_mels] = _mel_bank(n_mels)
    mel = np.log(spec @ bank.T + 1e-10)
    energy = 10 * np.log10(np.sum(fr ** 2, axis=1) + 1e-10)
    return mel.astype(np.float32), energy.astype(np.float32)


def voiced(energy: np.ndarray) -> np.ndarray:
    """Frames loud enough to carry the voice (relative to this clip's own loudest)."""
    if not len(energy):
        return np.zeros(0, dtype=bool)
    return energy > max(np.percentile(energy, 95) - 30, -60)


def mfcc_embedding(x: np.ndarray) -> np.ndarray | None:
    """A voice as numbers: mean and spread of 19 cepstral coefficients and their change, over the voiced frames."""
    global _DCT
    mel, energy = logmel(x)
    keep = voiced(energy)
    if keep.sum() < MIN_CHECK_S * RATE / HOP * 0.6:
        return None
    if _DCT is None:
        k = np.arange(N_MELS)
        _DCT = np.cos(np.pi / N_MELS * (k[None, :] + 0.5) * np.arange(N_MFCC)[:, None]).astype(np.float32)
    c = (mel @ _DCT.T)[:, 1:]                                  # c0 is loudness: not the voice
    d = np.vstack([np.zeros((1, c.shape[1]), np.float32), np.diff(c, axis=0)])
    c, d = c[keep], d[keep]
    c = c - c.mean(axis=0)                                     # the microphone's colour cancels out...
    v = np.concatenate([np.sqrt((c ** 2).mean(axis=0)), d.std(axis=0),
                        (c[:, :12] ** 3).mean(axis=0) / (np.abs(c[:, :12]).mean(axis=0) ** 3 + 1e-6) * 0.1])
    raw = mel[keep].mean(axis=0)                               # ...but the spectral envelope's shape is kept
    raw = (raw - raw.mean()) / (raw.std() + 1e-6)
    v = np.concatenate([v / (np.linalg.norm(v) + 1e-9), raw / (np.linalg.norm(raw) + 1e-9) * 0.8])
    return v / (np.linalg.norm(v) + 1e-9)


def _kaldi_bank() -> np.ndarray:
    mel = lambda f: 1127 * np.log(1 + f / 700)
    pts = np.linspace(mel(20), mel(8000), 82)
    fm = mel(np.arange(N_FFT // 2 + 1) * RATE / N_FFT)
    fb = np.zeros((80, N_FFT // 2 + 1), dtype=np.float32)
    for i in range(80):
        lo, c, hi = pts[i], pts[i + 1], pts[i + 2]
        fb[i] = np.maximum(0, np.minimum((fm - lo) / (c - lo), (hi - fm) / (hi - c)))
    return fb


_KALDI: dict = {}


def kaldi_fbank(x: np.ndarray) -> np.ndarray:
    """80 log-mel energies per 10 ms the way Kaldi makes them (what speaker networks such as WeSpeaker learned on):
    25 ms Povey windows, DC removed, pre-emphasis 0.97, power spectrum, mel 20-8000 Hz, natural log."""
    if not _KALDI:
        _KALDI["bank"] = _kaldi_bank()
        _KALDI["win"] = ((0.5 - 0.5 * np.cos(2 * np.pi * np.arange(WIN) / (WIN - 1))) ** 0.85).astype(np.float32)
    x = x * 32768
    if len(x) < WIN:
        return np.zeros((0, 80), dtype=np.float32)
    n = 1 + (len(x) - WIN) // HOP
    fr = x[np.arange(WIN)[None, :] + HOP * np.arange(n)[:, None]]
    fr = fr - fr.mean(axis=1, keepdims=True)
    fr = np.concatenate([fr[:, :1] * 0.03, fr[:, 1:] - 0.97 * fr[:, :-1]], axis=1) * _KALDI["win"]
    spec = np.abs(np.fft.rfft(fr, N_FFT)) ** 2
    return np.log(np.maximum(spec @ _KALDI["bank"].T, 1.2e-7)).astype(np.float32)


class _Onnx:
    """A speaker-embedding network, when one is installed: much better at telling voices apart."""

    def __init__(self, path: Path):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2                        # a check shouldn't take every core from the rest of ROSE
        self.s = ort.InferenceSession(str(path), opts, providers=["CPUExecutionProvider"])
        self.inp = self.s.get_inputs()[0].name

    def __call__(self, x: np.ndarray) -> np.ndarray | None:
        _, energy = logmel(x)
        if voiced(energy).sum() < MIN_CHECK_S * RATE / HOP * 0.6:
            return None
        f = kaldi_fbank(x)
        f = f - f.mean(axis=0)
        out = self.s.run(None, {self.inp: f[None]})[0].reshape(-1)
        return out / (np.linalg.norm(out) + 1e-9)


_embedder = {"fn": None, "kind": ""}               # the best one installed: what a new voiceprint uses
_model: dict = {}
# What voices in general sound like (22 other voices, shipped with ROSE): a voice is judged by how it differs from
# these, not by what every voice has in common. Only for the spectrum embedding.
BACKGROUND = Path(__file__).with_name("voicegate_bg.npz")
_bg: dict = {}


def _background() -> dict:
    if not _bg:
        try:
            d = np.load(BACKGROUND)
            _bg.update(mu=d["mu"], sd=d["sd"])
            e = (d["emb"] - d["mu"]) / d["sd"]
            _bg["emb"] = e / (np.linalg.norm(e, axis=1, keepdims=True) + 1e-9)
        except (OSError, KeyError, ValueError):
            _bg["mu"] = None
    return _bg


def _spectrum(x: np.ndarray) -> np.ndarray | None:
    v = mfcc_embedding(x)
    bg = _background()
    if v is None or bg.get("mu") is None:
        return v
    z = (v - bg["mu"]) / bg["sd"]
    return z / (np.linalg.norm(z) + 1e-9)


def _load_model():
    if "fn" not in _model:
        _model["fn"] = None
        if MODEL.is_file():
            try:
                _model["fn"] = _Onnx(MODEL)
                log.info("speaker model loaded (%s)", MODEL.name)
            except Exception as e:                           # noqa: BLE001
                log.warning("speaker model unusable (%s); using the spectrum instead", e)
    return _model["fn"]


def embed(pcm, kind: str = "") -> np.ndarray | None:
    """A voice as a unit vector. `kind` asks for one way of measuring ("model" or "spectrum"): a voiceprint is always
    compared by the way it was learned. Without it, the best installed way (the network when its file is there)."""
    if kind == "spectrum":
        return _spectrum(_pcm(pcm))
    if kind == "model":
        fn = _load_model()
        return fn(_pcm(pcm)) if fn else None
    if _embedder["fn"] is None:
        fn = _load_model()
        _embedder["fn"], _embedder["kind"] = (fn, "model") if fn else (_spectrum, "spectrum")
    return _embedder["fn"](_pcm(pcm))


# ---- music ------------------------------------------------------------------------------------------------------
def music_likeness(pcm) -> float:
    """0 (a voice) .. 1 (music). Two signs of music, either is enough:
      - held notes: speech dips between its syllables several times a second (each frame compared with the loudest
        within 150 ms, so background noise doesn't hide the dips); a held chord or a sung vowel doesn't.
      - a beat: music's loudness repeats at a steady tempo; speech's never does.
    A voice over quiet music keeps its dips and has no steady beat of its own, so it still scores low."""
    from numpy.lib.stride_tricks import sliding_window_view
    x = _pcm(pcm)
    _, energy = logmel(x)
    if len(energy) < 60:
        return 0.0
    e = np.convolve(energy, np.ones(3) / 3, "same")
    local_max = sliding_window_view(np.pad(e, 15, mode="edge"), 31).max(axis=1)
    dips = float(np.mean(e < local_max - 6))                                   # speech ~0.35-0.7, held music ~0
    held = 1 - min(1.0, dips / 0.3)
    env = np.maximum(energy - energy.max(), -50)
    env = env - np.convolve(env, np.ones(51) / 51, "same")
    ac = np.correlate(env, env, "full")[len(env) - 1:]
    ac = ac / (ac[0] + 1e-9)
    beat = float(ac[20:min(100, len(ac))].max()) if len(ac) > 30 else 0.0       # speech ~0.1-0.3, a beat ~0.8
    steady = float(np.clip((beat - 0.4) / 0.3, 0, 1))
    return float(max(held, steady))


# ---- the voiceprint ---------------------------------------------------------------------------------------------
class Gate:
    def __init__(self):
        self.lock = threading.Lock()
        self.samples: list[np.ndarray] = []
        self.centroid: np.ndarray | None = None
        self.threshold = 0.0
        self.kind = ""
        self.enabled = True
        self.enrolling_until = 0.0
        self.enroll_audio: list[np.ndarray] = []
        self.enroll_voiced = 0.0
        self.last_rejected: bytes | None = None
        self.on_enrolled = None                       # called with a sentence when an enrolment ends
        self.last_reinforce = 0.0
        self.reinforced = 0
        self.load()

    # file
    def load(self):
        try:
            d = np.load(PRINT, allow_pickle=False)
            self.samples = list(d["samples"])
            self.kind = str(d["kind"])
            meta = json.loads(str(d["meta"]))
            self.enabled = bool(meta.get("enabled", True))
            self._fit()
        except (OSError, KeyError, ValueError):
            self.samples, self.centroid = [], None

    def save(self):
        PRINT.parent.mkdir(parents=True, exist_ok=True)
        tmp = PRINT.with_name(PRINT.stem + ".tmp.npz")
        np.savez(tmp, samples=np.array(self.samples, dtype=np.float32), kind=self.kind,
                 meta=json.dumps({"enabled": self.enabled, "saved": time.time()}))
        os.replace(tmp, PRINT)
        os.chmod(PRINT, 0o600)

    def _fit(self):
        if len(self.samples) < 3:
            self.centroid = None
            return
        S = np.array(self.samples, dtype=np.float32)
        total = S.sum(axis=0)
        self.centroid = total / (np.linalg.norm(total) + 1e-9)
        # How like his voice is a sample of it that the average was NOT made from (leave one out)...
        own = np.array([float(s @ ((total - s) / (np.linalg.norm(total - s) + 1e-9))) for s in S])
        lo = float(np.percentile(own, 10))
        bg = _background().get("emb") if self.kind == "spectrum" else None
        if bg is not None:
            # ...and how like it are other people's voices. The line goes between the two.
            hi = float(np.percentile(bg @ self.centroid, 99))
            self.threshold = 0.7 * lo + 0.3 * hi if lo > hi else hi + 0.02     # nearer his side: strangers kept out
        elif self.kind == "model":
            # The network puts one voice near 0.6-0.9 and two different people below ~0.3: a line a little under his
            # own, kept between 0.35 and 0.45, lets his voice through on a bad mic and still keeps others out.
            self.threshold = float(np.clip(lo - 0.15, 0.35, 0.45))
        else:
            self.threshold = lo - 0.05

    @property
    def learned(self) -> bool:
        return self.centroid is not None

    def active(self) -> bool:
        return self.learned and self.enabled

    # learning
    def start_enrolment(self, seconds: float = ENROLL_MAX_S) -> str:
        with self.lock:
            self.enrolling_until = time.monotonic() + seconds
            self.enroll_audio, self.enroll_voiced = [], 0.0
        return ("Listening to learn your voice. Talk normally for about twenty seconds: read something aloud, or tell me "
                "about your day. Only you, please, with no music playing.")

    def enrolling(self) -> bool:
        return time.monotonic() < self.enrolling_until

    def _enrol_add(self, x: np.ndarray):
        _, energy = logmel(x)
        self.enroll_audio.append(x)
        self.enroll_voiced += float(voiced(energy).sum() * HOP / RATE)
        if self.enroll_voiced >= ENROLL_TARGET_S:
            self.enrolling_until = 0.0
            threading.Thread(target=self._finish_enrolment, daemon=True).start()

    def _finish_enrolment(self):
        msg = self.learn_from(self.enroll_audio)
        self.enroll_audio = []
        if self.on_enrolled:
            self.on_enrolled(msg)

    def learn_from(self, clips: list[np.ndarray]) -> str:
        """Cuts the recordings into ~2 s pieces and learns the voice from them (replacing any earlier voiceprint)."""
        x = np.concatenate([_pcm(c) for c in clips]) if clips else np.zeros(0, np.float32)
        pieces = [x[i:i + 2 * RATE] for i in range(0, max(0, len(x) - RATE), int(1.5 * RATE))]
        _embedder["fn"] = None
        _model.clear()                                       # a model installed since start is picked up
        vecs = [v for v in (embed(p) for p in pieces) if v is not None]
        if len(vecs) < 4:
            return "error: I didn't hear enough of your voice; try again somewhere quiet and talk for longer"
        with self.lock:
            self.samples, self.kind, self.enabled = vecs[:60], _embedder["kind"], True
            self._fit()
            self.save()
        log.info("learned the voice from %d pieces (%s), threshold %.3f", len(vecs), self.kind, self.threshold)
        return (f"Got it: I know your voice now ({len(vecs)} samples). I'll only listen to you; if I ever ignore you, "
                "say \"that was me\".")

    def add_last_rejected(self) -> str:
        if not self.last_rejected:
            return "There's nothing I ignored recently."
        v = embed(self.last_rejected, self.kind)
        if v is None:
            return "That sound was too short to learn from."
        with self.lock:
            self.samples = (self.samples + [v])[-60:]
            self._fit()
            self.save()
            self.last_rejected = None
        return "Thanks, I've added that to your voice."

    def _maybe_reinforce(self, x: np.ndarray, s: float, now: float | None = None) -> bool:
        """Adds a clearly-his turn to the voiceprint (rarely; see REINFORCE_*). True when it did."""
        now = now or time.time()
        if (s < self.threshold + REINFORCE_MARGIN or len(x) < REINFORCE_MIN_S * RATE
                or now - self.last_reinforce < REINFORCE_EVERY_S):
            return False
        v = embed(x, self.kind)
        if v is None or self.centroid is None or v.shape != self.centroid.shape:
            return False
        with self.lock:
            keep = self.samples[:KEEP_ENROLLED]
            self.samples = keep + (self.samples[KEEP_ENROLLED:] + [v])[-(MAX_SAMPLES - len(keep)):]
            self._fit()
            self.save()
            self.last_reinforce = now
            self.reinforced += 1
        log.info("voice lock: learned from a turn that was clearly his (%.2f); %d samples, line %.3f",
                 s, len(self.samples), self.threshold)
        return True

    def set_enabled(self, on: bool) -> str:
        if on and not self.learned:
            return "I don't know your voice yet. Say \"learn my voice\" first."
        with self.lock:
            self.enabled = on
            if self.learned:
                self.save()
        return "I'll only listen to your voice." if on else "I'll listen to anyone again."

    def forget(self) -> str:
        with self.lock:
            self.samples, self.centroid = [], None
            try:
                PRINT.unlink()
            except OSError:
                pass
        return "I've forgotten your voice."

    def status(self) -> str:
        if not self.learned:
            return "I don't know your voice yet; I listen to anyone (music is still filtered while media plays)."
        return (f"I know your voice ({len(self.samples)} samples, by its {self.kind}); voice check is "
                f"{'on' if self.enabled else 'off'}." + (
                    " A speaker model is installed now: say \"learn my voice\" again to use it, it's more accurate."
                    if self.kind == "spectrum" and MODEL.is_file() else ""))

    # deciding
    def score(self, pcm) -> float | None:
        if self.centroid is None:
            return None
        v = embed(pcm, self.kind)
        return None if v is None or v.shape != self.centroid.shape else float(v @ self.centroid)

    def check(self, pcm, music_playing: bool = False, final: bool = False) -> tuple[str, str]:
        """("owner" | "other" | "music" | "learning" | "wait", why). "wait": not enough voice yet to judge (only when
        not `final`). "learning": kept to learn his voice, not answered."""
        x = _pcm(pcm)
        if self.enrolling():
            if not final:
                return "wait", "learning your voice"
            self._enrol_add(x)
            return "learning", "learning your voice"             # heard, kept for the voiceprint, not answered
        if self.active():
            s = self.score(x)
            if s is None:
                return ("owner", "too short to judge") if final else ("wait", "too short yet")
            margin = 0.03 if music_playing else 0.0         # with something playing, a little stricter
            if s >= self.threshold + margin:
                if final and not music_playing:
                    self._maybe_reinforce(x, s)
                return "owner", f"voice {s:.2f} >= {self.threshold + margin:.2f}"
            if music_playing and music_likeness(x) >= MUSIC_LIMIT:
                return "music", f"music, and not your voice ({s:.2f})"
            return "other", f"voice {s:.2f} < {self.threshold + margin:.2f}"
        if music_playing:                                    # no voiceprint yet: only music can be told apart
            m = music_likeness(x)
            if m >= MUSIC_LIMIT:
                return "music", f"music {m:.2f}"
        return "owner", "no voice check"


gate = Gate()
_stats = {"owner": 0, "other": 0, "music": 0}


def allow(pcm, music_playing: bool = False, final: bool = True) -> str:
    """The decision the microphone path acts on (see Gate.check). Rejections are remembered for "that was me"."""
    try:
        verdict, why = gate.check(pcm, music_playing, final)
    except Exception as e:                                   # noqa: BLE001  (never lock him out on a bug)
        log.warning("voice check failed (%s): letting it through", e)
        return "owner"
    if verdict in ("other", "music") and final:
        gate.last_rejected = bytes(pcm) if not isinstance(pcm, np.ndarray) else (pcm * 32768).astype(np.int16).tobytes()
        log.info("ignored a sound that %s (%s)", "isn't you" if verdict == "other" else "is music", why)
        try:
            import analytics
            analytics.record("notice", "ignored_voice" if verdict == "other" else "ignored_music", True, 0, why)
        except Exception:                                    # noqa: BLE001
            pass
    if verdict in _stats:
        _stats[verdict] += 1
    return verdict
