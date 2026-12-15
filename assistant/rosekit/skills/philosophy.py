"""Philosophy chat: talk an idea through with Rose. She takes a side,
pushes back, names the philosopher who argued it, and asks you a question
back, so it's a conversation and not a lecture.
"""

from __future__ import annotations

from ..core.skills import Skill
from ..core.tools import tool

STYLE = ("For this conversation, be a thoughtful philosophy partner: take a clear position, give the strongest "
         "argument against the owner's view, name the thinker or school where it helps (Stoics, Kant, Hume, Camus, "
         "Buddhist thought, and so on), keep each turn to three or four spoken sentences, and end with one question "
         "back. Disagree kindly when you disagree.")


class Philosophy(Skill):
    name = "philosophy"

    @tool("philosophy_chat", "Start talking through a philosophical question with the owner.",
          {"question": {"type": "string"}}, ["question"])
    async def philosophy_chat(self, question: str) -> str:
        return f"{STYLE} The question is: {question}. Begin."

    @tool("thought_experiment", "Give the owner a short thought experiment to chew on.",
          {"theme": {"type": "string"}})
    async def thought_experiment(self, theme: str = "") -> str:
        about = f" about {theme}" if theme else ""
        return (f"{STYLE} Pose one classic or fresh thought experiment{about} in under five sentences, then ask "
                "what they'd do.")
