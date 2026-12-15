""""Wake up" and "mute": the two words ROSE always listens for, on this PC.

"Wake up" in ANY sentence (muted: "I'll be there, wake up Clove, open YouTube") unmutes her. "Mute" on its own ("mute",
"Rose, mute", "mute yourself") mutes her. The older phrases ("Rose, unmute", "start listening") still work.

Muted is also OBSERVATION MODE (base.py, interaction "observe_muted"): she still hears and learns, silently, and does
no tasks, while everything looks muted. The rest of this note is the original, for when that switch is off.

""Rose, unmute": the one thing ROSE still listens for while its microphone is muted.

While muted nothing reaches a brain or the cloud. This listener stays entirely on the PC: speech is cut into short
utterances and read by the small local Whisper that turn-taking already loads, and only a short phrase that asks ROSE
to listen again ("Rose, unmute", "unmute yourself", "start listening") does anything, and only in his voice once
ROSE knows it (voicegate.py). Everything else is dropped where it was heard. "voice_unmute" off (Preferences) turns
this listener off, for a mute that ignores everything.
"""
import collections
import logging
import re
import threading
import time

import numpy as np

log = logging.getLogger("rose.unmute")
RATE = 16000
END_SILENCE_S = 0.5
MAX_UTT_S = 10.0          # "wake up" may be anywhere in a sentence this long
SETTLE_S = 4.0           # a wake-up this soon after muting is noise or a hallucination
MAX_MUTE_S = 3.0          # awake: only a short utterance can be the word "mute"
UNMUTE = re.compile(r"^\W*(?:(?:hey|ok|okay|अरे)\W+)?(?:cl[oa]ve?s?|klove|rose|क्लोव)?\W*(?:please\W+)?"
                    r"(?:un ?mute(?: yourself| your (?:mic|microphone))?(?: karo| kar do)?|start listening(?: again)?|"
                    r"listen (?:again|to me)|turn (?:your|the) (?:mic|microphone) (?:back )?on|i'?m back|"
                    r"अनम्यूट(?: करो| कर दो)?|सुनो|सुनना शुरू करो|माइक (?:चालू|ऑन) करो)\W*(?:please|now|अब)?\W*$", re.I)


WAKE_UP = re.compile(r"\bwake[ -]?up\b|\bwakeup\b|जाग\s?जाओ|जागो|उठ\s?जाओ|उठो", re.I)
MUTE = re.compile(r"^\W*(?:(?:hey|ok|okay|अरे)\W+)?(?:cl[oa]ve?s?|klove|rose|क्लोव)?\W*(?:please\W+)?"
                  r"(?:mute|म्यूट)(?: yourself| your (?:mic|microphone)| now| please| karo| kar do| करो| कर दो)*\W*$", re.I)


def is_unmute(text: str) -> bool:
    t = (text or "").strip()
    return bool(UNMUTE.match(t) or WAKE_UP.search(t))


def is_mute(text: str) -> bool:
    """Just the word, said to her ("mute", "Rose, mute", "mute yourself"): not "don't mute", not "mute the tab"."""
    return bool(MUTE.match((text or "").strip()))


class UnmuteListener:
    def __init__(self, a):
        self.a = a
        self.preroll = collections.deque(maxlen=12)
        self.utt = bytearray()
        self.in_utt = False
        self.last_voice = 0.0
        self.busy = False
        self.muted_since = -1e9

    def enabled(self) -> bool:
        import interaction
        return interaction.get().get("voice_unmute", True)

    def on_audio(self, data: bytes, voice: bool, now: float):
        """Audio thread, muted or not: muted, a sentence up to MAX_UTT_S is read for "wake up"; awake, only a short
        utterance, for the word "mute"."""
        if not self.enabled():
            return
        if voice:
            if not self.in_utt:
                self.in_utt, self.utt = True, bytearray(b"".join(self.preroll))
                self.preroll.clear()
            self.last_voice = now
        if not self.in_utt:
            self.preroll.append(data)
            return
        self.utt.extend(data)
        limit = MAX_UTT_S if self.a.muted else MAX_MUTE_S
        if now - self.last_voice > END_SILENCE_S or len(self.utt) > RATE * 2 * limit:
            self.in_utt = False
            if RATE * 2 * 0.3 < len(self.utt) <= RATE * 2 * limit and not self.busy:
                self.busy = True
                threading.Thread(target=self._check, args=(bytes(self.utt), bool(self.a.muted)), daemon=True).start()

    def _check(self, pcm: bytes, was_muted: bool):
        try:
            from turn_taking import Recogniser, has_speech
            import voicegate
            media = getattr(self.a, "media", None)
            playing = bool(media and getattr(media, "playing", False))
            if not has_speech(pcm) or voicegate.allow(pcm, playing, True) != "owner":
                return
            rec = Recogniser.shared()
            if getattr(rec, "model", None) is None:
                return
            x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768
            with rec.lock:
                # No initial prompt: Whisper repeats a prompt back from noise and music ("Rose, wake up.").
                segs, _ = rec.model.transcribe(x, beam_size=1, vad_filter=False, without_timestamps=True,
                                               condition_on_previous_text=False)
                segs = list(segs)
            real = [s for s in segs if s.no_speech_prob < 0.5 and s.avg_logprob > -1.0]    # sure it was speech, and sure of the words
            text = " ".join(s.text for s in real).strip()
            if playing and not re.search(r"cl[oa]ve?s?|klove|rose|क्लोव", text, re.I):
                return                                           # with sound playing, only when she is called by name
            if was_muted and time.monotonic() - self.muted_since < SETTLE_S:
                return                                           # right after muting: a tail of noise, not a wake-up
            if was_muted and self.a.muted and is_unmute(text):
                log.info("woken by voice (%r)", text)
                self.a.loop.call_soon_threadsafe(self._unmute, text)
            elif not was_muted and not self.a.muted and is_mute(text):
                log.info("muted by the word (%r)", text)
                self.a.loop.call_soon_threadsafe(self._mute)
        except Exception as e:                                       # noqa: BLE001
            log.warning("wake/mute check failed: %s", e)
        finally:
            self.busy = False

    def _mute(self):
        self.muted_since = time.monotonic()
        import sounds
        self.a.stop_speaking()
        self.a.set_muted(True)
        sounds.play(self.a, "sleep")

    def _unmute(self, text: str = ""):
        import asyncio
        import sounds
        self.a.set_muted(False)
        sounds.play(self.a, "wake")
        self.a.wake.wake("unmuted")
        said = re.sub(r"\s+", " ", text)[:200]
        asyncio.create_task(self.a.notify(
            f"[System note] He just woke you by voice, saying: \"{said}\". If that sentence asked for something besides "
            "waking you, do it now; if it was only a wake-up, say only \"I'm listening, sir.\""))
