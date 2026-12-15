"""Speaker-aware microphone: what comes out of the speakers is taken out of what the microphone hears.

The microphone hears the speakers, so a video's talking, a song's lyrics or a call's other side reach ROSE as if he
had said them. ROSE knows what is playing: it records the default output's monitor (what is sent to the speakers) and an
adaptive filter learns how that sound reaches the microphone (the delay, the room) and subtracts it, frame by frame. His own
voice is not in the monitor, so it stays. It is an echo canceller of the usual kind (a partitioned frequency-domain NLMS,
with the update frozen while he talks over the sound).

No setting of the desktop is changed and nothing is recorded to disk: the monitor is only read into memory. Off with
interaction "speaker_aware" (Preferences) or SPEAKER_AWARE=off.
"""
import logging
import subprocess
import threading
import time

import numpy as np

log = logging.getLogger("rose.speaker")
RATE = 16000
BLOCK = 320                 # 20 ms
PARTS = 12                  # 12 x 20 ms = 240 ms of echo path
MU = 0.8
LEAD = 640                  # keep the reference this far ahead (40 ms), so the echo never arrives before its source


class EchoCanceller:
    """Partitioned-block frequency-domain adaptive filter. process(mic, ref) takes equal-length int16 arrays."""

    def __init__(self, parts: int = PARTS, block: int = BLOCK, mu: float = MU):
        self.P, self.N, self.mu = parts, block, mu
        self.W = np.zeros((parts, block + 1), dtype=np.complex64)
        self.X = np.zeros((parts, block + 1), dtype=np.complex64)
        self.prev = np.zeros(block, dtype=np.float32)
        self.pow = np.full(block + 1, 1e3, dtype=np.float32)
        self.ratio = 1.0                    # residual / microphone, smoothed: below ~0.7 the filter has learned the echo
        self.resid = 0.0                    # the usual residual once learned (what is left with nobody talking over)
        self.active = False

    def process_block(self, d: np.ndarray, x: np.ndarray) -> np.ndarray:
        N = self.N
        xx = np.concatenate([self.prev, x]).astype(np.float32)
        self.prev = x.astype(np.float32)
        Xf = np.fft.rfft(xx).astype(np.complex64)
        self.X = np.roll(self.X, 1, axis=0)
        self.X[0] = Xf
        y = np.fft.irfft((self.W * self.X).sum(axis=0))[N:].astype(np.float32)
        e = d - y
        rx = float(np.sqrt(np.mean(x ** 2)))
        rd = float(np.sqrt(np.mean(d ** 2)))
        re = float(np.sqrt(np.mean(e ** 2)))
        self.active = rx > 30.0                                     # something is playing
        if self.active:
            self.pow = 0.9 * self.pow + 0.1 * (np.abs(Xf) ** 2).astype(np.float32)
            # He talks over the sound when the residual jumps well above what it settled at: freeze then, or his voice
            # would be learned as echo. Until the filter has learned anything it always adapts.
            learned = self.ratio < 0.7 and self.resid > 0
            double_talk = learned and re > 2.5 * self.resid + 200.0
            if not double_talk:
                if rd > 1.0:
                    self.ratio = 0.97 * self.ratio + 0.03 * min(re / rd, 2.0)
                self.resid = re if self.resid == 0 else 0.97 * self.resid + 0.03 * re
                E = np.fft.rfft(np.concatenate([np.zeros(N, dtype=np.float32), e])).astype(np.complex64)
                G = (np.conj(self.X) * E[None, :]) / (self.pow[None, :] * self.P + 1.0)
                g = np.fft.irfft(G, axis=1)
                g[:, N:] = 0
                self.W += (self.mu * np.fft.rfft(g, axis=1)).astype(np.complex64)
        return e if self.active else d.astype(np.float32)


class ReferenceTap:
    """What goes to the speakers, read from the default output's monitor (parec) into a small buffer."""

    def __init__(self):
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.sink = ""
        self.last = 0.0
        self.stop = False

    def start(self, sink: str):
        self.close()
        if not sink:
            return
        self.sink, self.stop = sink, False
        try:
            self.proc = subprocess.Popen(["parec", "-d", sink + ".monitor", f"--rate={RATE}", "--channels=1", "--format=s16le",
                                          "--raw", "--latency-msec=20"], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        except OSError as e:
            log.warning("speaker-aware: parec unavailable (%s)", e)
            self.proc = None
            return
        threading.Thread(target=self._read, args=(self.proc,), daemon=True).start()
        log.info("speaker-aware: listening to what goes to %s", sink)

    def _read(self, proc):
        while not self.stop and proc.poll() is None:
            data = proc.stdout.read(640)
            if not data:
                break
            with self.lock:
                self.buf.extend(data)
                self.last = time.monotonic()
                if len(self.buf) > RATE * 2 * 2:                      # never more than 2 s behind
                    del self.buf[: len(self.buf) - RATE * 2 * 2]

    def take(self, samples: int) -> np.ndarray | None:
        """The next `samples` of reference, in step with the microphone; None if the tap isn't delivering."""
        with self.lock:
            if self.proc is None or time.monotonic() - self.last > 1.0:
                return None
            want = samples * 2
            if len(self.buf) > want + LEAD * 2 + 3200:                # drifted far ahead: skip, keeping the lead
                del self.buf[: len(self.buf) - want - LEAD * 2]
            if len(self.buf) < want:
                out = np.frombuffer(bytes(self.buf), dtype=np.int16)
                self.buf.clear()
                return np.concatenate([out, np.zeros(samples - len(out), dtype=np.int16)])
            out = np.frombuffer(bytes(self.buf[:want]), dtype=np.int16)
            del self.buf[:want]
            return out

    def close(self):
        self.stop = True
        p, self.proc = self.proc, None
        if p is not None:
            try:
                p.terminate()
            except OSError:
                pass
            self.buf.clear()


class SpeakerAware:
    """The microphone path's filter: feed() takes whatever size of int16 audio the microphone gives and returns the same
    amount, with the speakers' sound taken out. Anything that goes wrong passes the microphone through unchanged."""

    def __init__(self, enabled: bool = True):
        self.enabled = enabled
        self.tap = ReferenceTap()
        self.aec = EchoCanceller()
        self.pending_mic = np.zeros(0, dtype=np.int16)
        self.out = np.zeros(0, dtype=np.int16)
        self.sink = ""
        self.cancelled_db = 0.0
        self._in2 = self._out2 = 0.0           # energy in and out while something plays, for the log
        self._said = time.monotonic()

    def follow(self, sink: str, wanted: bool = True):
        """The output the sound goes to (changes with headphones and Bluetooth): re-point the tap. wanted=False (his
        setting is off) stops it and passes the microphone through."""
        if not wanted:
            if self.sink:
                self.tap.close()
                self.sink = ""
                self.pending_mic = np.zeros(0, dtype=np.int16)
            self.enabled = False
            return
        if not self.enabled and self.sink == "":
            self.enabled = True                                      # switched back on
        if sink and sink != self.sink and self.enabled:
            self.sink = sink
            self.aec = EchoCanceller()
            self.tap.start(sink)

    @property
    def playing(self) -> bool:
        return self.enabled and self.aec.active

    def feed(self, data: bytes) -> bytes:
        if not self.enabled or self.tap.proc is None:
            return data
        try:
            mic = np.concatenate([self.pending_mic, np.frombuffer(data, dtype=np.int16)])
            outs = []
            while len(mic) >= BLOCK:
                d, mic = mic[:BLOCK], mic[BLOCK:]
                ref = self.tap.take(BLOCK)
                if ref is None:
                    outs.append(d.astype(np.float32))
                    continue
                outs.append(self.aec.process_block(d.astype(np.float32), ref.astype(np.float32)))
            self.pending_mic = mic
            if not outs:
                return b""
            cleaned = np.clip(np.concatenate(outs), -32768, 32767)
            if self.aec.active:
                self._in2 += float(np.sum(np.square(np.frombuffer(data, dtype=np.int16).astype(np.float32))))
                self._out2 += float(np.sum(np.square(cleaned)))
            elif self._in2 and time.monotonic() - self._said > 5:    # the sound stopped: say how much of it was taken out
                if self._out2 > 0:
                    self.cancelled_db = 10 * np.log10(self._in2 / self._out2)
                    log.info("speaker-aware: while that played, %.0f dB of it was taken out of the microphone", self.cancelled_db)
                self._in2 = self._out2 = 0.0
                self._said = time.monotonic()
            return cleaned.astype(np.int16).tobytes()
        except Exception:                                            # noqa: BLE001  (never lose the microphone)
            log.warning("speaker-aware failed; microphone passed through", exc_info=True)
            self.enabled = False
            return data

    def close(self):
        self.tap.close()
