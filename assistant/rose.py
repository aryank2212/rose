"""Rose = the shared assistant + its three brains."""
from base import Assistant
from brain_backup import BackupBrain
from brain_gemini import GeminiBrain
from brain_hybrid import HybridBrain
from brain_local import LocalBrain


class Rose(Assistant):
    def __init__(self, ui, speaker=None):
        super().__init__(ui, speaker)
        self.brains = {"gemini": GeminiBrain(self), "hybrid": HybridBrain(self), "backup": BackupBrain(self),
                       "qwen": LocalBrain(self)}
