"""Chess coach: Lichess puzzles by voice, a game against Stockfish by
voice, and a review of your last Lichess game that explains your mistakes.

Moves are spoken naturally: "knight to f3", "e4", "bishop takes c6",
"castle kingside", "e8 queen". The board is shown on the notch.

Needs the python-chess package (pip install chess). Playing and reviewing
also need Stockfish installed (pacman -S stockfish, apt install stockfish,
or winget install Stockfish.Stockfish).
"""

from __future__ import annotations

import json
import re
import shutil

import httpx

from ..core.skills import Skill
from ..core.tools import tool

PIECE_WORDS = {"king": "K", "queen": "Q", "rook": "R", "castle": "R", "bishop": "B", "knight": "N", "night": "N",
               "horse": "N", "pawn": "P"}
NUMBER_WORDS = {"one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7",
                "eight": "8", "for": "4", "to": "", "too": ""}
FILE_WORDS = {"alpha": "a", "bravo": "b", "charlie": "c", "delta": "d", "echo": "e", "foxtrot": "f",
              "golf": "g", "hotel": "h", "bee": "b", "see": "c", "sea": "c", "dee": "d", "gee": "g"}


def _chess():
    try:
        import chess  # noqa: PLC0415

        return chess
    except ImportError as exc:
        raise RuntimeError("The chess coach needs python-chess. Install it with: pip install chess") from exc


def normalise_spoken(text: str) -> str:
    t = text.lower().replace("-", " ")
    t = re.sub(r"\b([a-h])\s+(one|two|three|four|five|six|seven|eight|[1-8])\b",
               lambda m: m.group(1) + NUMBER_WORDS.get(m.group(2), m.group(2)), t)
    for w, f in FILE_WORDS.items():
        t = re.sub(rf"\b{w}\s+([1-8])\b", rf"{f}\1", t)
    return t


def parse_spoken_move(board, text: str):  # noqa: ANN001, ANN201
    """Turn what you said into a legal move on this board, or explain why not."""
    chess = _chess()
    t = normalise_spoken(text)
    legal = list(board.legal_moves)
    if "castle" in t or "castles" in t or "o o" in t:
        long = any(w in t for w in ("queen side", "queenside", "long", "o o o"))
        for m in legal:
            if board.is_castling(m) and (board.is_queenside_castling(m) == long):
                return m
        raise ValueError("You can't castle that way right now.")
    # Plain notation first: "Nf3", "exd5", "e2e4".
    compact = t.replace(" ", "")
    for cand in (text.strip(), compact):
        try:
            return board.parse_san(cand)
        except ValueError:
            pass
        try:
            m = chess.Move.from_uci(cand)
            if m in legal:
                return m
        except ValueError:
            pass
    squares = re.findall(r"\b([a-h][1-8])\b", t)
    if not squares:
        raise ValueError("I didn't catch a square. Say it like knight to f3.")
    dest = chess.parse_square(squares[-1])
    piece = next((PIECE_WORDS[w] for w in re.findall(r"[a-z]+", t) if w in PIECE_WORDS), None)
    promo = None
    m_promo = re.search(r"(promote|promotes|equals|=)?\s*(queen|rook|bishop|knight)\s*$", t)
    if m_promo and squares and t.strip().endswith(m_promo.group(2)) and squares[-1][1] in "18":
        promo = {"queen": chess.QUEEN, "rook": chess.ROOK, "bishop": chess.BISHOP, "knight": chess.KNIGHT}[m_promo.group(2)]
        if piece == {"queen": "Q", "rook": "R", "bishop": "B", "knight": "N"}[m_promo.group(2)]:
            piece = "P"
    cands = [m for m in legal if m.to_square == dest]
    if piece:
        ptype = {"K": chess.KING, "Q": chess.QUEEN, "R": chess.ROOK, "B": chess.BISHOP, "N": chess.KNIGHT,
                 "P": chess.PAWN}[piece]
        cands = [m for m in cands if board.piece_type_at(m.from_square) == ptype]
    if len(squares) >= 2:
        src = chess.parse_square(squares[-2])
        cands = [m for m in cands if m.from_square == src] or cands
    else:
        lone_file = re.search(r"\b([a-h])\s+(takes|captures|x)\b", t)
        if lone_file:
            cands = [m for m in cands if chess.square_file(m.from_square) == "abcdefgh".index(lone_file.group(1))]
    if promo:
        cands = [m for m in cands if m.promotion == promo]
    elif any(m.promotion for m in cands):
        cands = [m for m in cands if m.promotion in (None, chess.QUEEN)]
    if len(cands) == 1:
        return cands[0]
    if not cands:
        raise ValueError(f"That isn't a legal move here.")
    names = ", ".join(board.san(m) for m in cands)
    raise ValueError(f"That could be {names}. Which one?")


def spoken_san(san: str) -> str:
    """'Nxf3+' becomes 'knight takes f3, check' for the English voice."""
    if san.startswith("O-O-O"):
        return "castles queenside"
    if san.startswith("O-O"):
        return "castles kingside"
    names = {"K": "king", "Q": "queen", "R": "rook", "B": "bishop", "N": "knight"}
    out = names.get(san[0], "") + " " if san[0] in names else ""
    body = san[1:] if san[0] in names else san
    body = body.replace("x", " takes ").replace("+", ", check").replace("#", ", checkmate")
    body = re.sub(r"=([QRBN])", lambda m: " promotes to " + names[m.group(1)], body)
    return re.sub(r"\s+", " ", out + body).strip()


class ChessCoach(Skill):
    name = "chess_coach"

    def __init__(self, ctx) -> None:  # noqa: ANN001
        super().__init__(ctx)
        self.board = None
        self.mode = ""          # "puzzle" or "game"
        self.solution: list[str] = []
        self.engine = None
        self.my_color = True

    async def stop(self) -> None:
        await self._close_engine()

    async def _close_engine(self) -> None:
        if self.engine is not None:
            try:
                await self.engine.quit()
            except Exception:  # noqa: BLE001
                pass
            self.engine = None

    async def _engine(self):  # noqa: ANN202
        if self.engine is None:
            import chess.engine  # noqa: PLC0415

            exe = self.ctx.settings.get("chess", "stockfish")
            path = shutil.which(exe) or exe
            if not shutil.which(path) and not __import__("os").path.exists(path):
                raise RuntimeError("Stockfish isn't installed. Install it, or set [chess] stockfish to its path.")
            _transport, self.engine = await chess.engine.popen_uci(path)
            await self.engine.configure({"Skill Level": int(self.ctx.settings.get("chess", "level"))})
        return self.engine

    def _show(self) -> None:
        if self.board is not None:
            flip = not self.my_color
            text = self.board.transform(_chess().flip_vertical).transform(_chess().flip_horizontal).unicode(
                borders=False) if flip else self.board.unicode(borders=False)
            self.ctx.show("chess", text)

    # -- puzzles --------------------------------------------------------------
    @tool("chess_puzzle", "Start today's Lichess puzzle, solved by voice.")
    async def chess_puzzle(self) -> str:
        chess = _chess()
        import chess.pgn  # noqa: PLC0415
        import io  # noqa: PLC0415

        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://lichess.org/api/puzzle/daily")
            r.raise_for_status()
            data = r.json()
        game = chess.pgn.read_game(io.StringIO(data["game"]["pgn"]))
        board = game.board()
        for mv in game.mainline_moves():
            board.push(mv)
        sol = list(data["puzzle"]["solution"])
        if chess.Move.from_uci(sol[0]) not in board.legal_moves:
            # Older format: the puzzle starts one ply later.
            board = game.board()
            for i, mv in enumerate(game.mainline_moves()):
                if i > int(data["puzzle"]["initialPly"]):
                    break
                board.push(mv)
        self.board, self.mode, self.solution = board, "puzzle", sol
        self.my_color = board.turn
        self._show()
        side = "white" if board.turn else "black"
        last = board.peek() if board.move_stack else None
        before = ""
        if last is not None:
            b2 = board.copy()
            b2.pop()
            before = f" Your opponent just played {spoken_san(b2.san(last))}."
        themes = ", ".join(data["puzzle"].get("themes", [])[:2])
        return (f"Puzzle rated {data['puzzle'].get('rating')}. You're {side}.{before} Find the best move. "
                f"The board is on your screen." + (f" Hint words: {themes}." if themes and False else ""))

    @tool("chess_move", "Make a chess move in the current puzzle or game, as spoken (e.g. 'knight to f3').",
          {"move": {"type": "string"}}, ["move"])
    async def chess_move(self, move: str) -> str:
        if self.board is None:
            return "There's no chess game going. Say: chess puzzle, or play chess."
        try:
            mv = parse_spoken_move(self.board, move)
        except ValueError as exc:
            return str(exc)
        san = self.board.san(mv)
        if self.mode == "puzzle":
            want = self.solution[0]
            if mv.uci() != want:
                b2 = self.board.copy()
                b2.push(mv)
                if b2.is_checkmate():  # any mate in one counts
                    self.board.push(mv)
                    self._show()
                    self.board = None
                    return f"{spoken_san(san)}. Checkmate. Puzzle solved."
                return f"{spoken_san(san)} isn't it. Try again, or say chess hint."
            self.board.push(mv)
            self.solution.pop(0)
            if not self.solution:
                self._show()
                self.board = None
                return f"{spoken_san(san)}. Correct, puzzle solved."
            reply = _chess().Move.from_uci(self.solution.pop(0))
            reply_san = self.board.san(reply)
            self.board.push(reply)
            self._show()
            if not self.solution:
                self.board = None
                return f"{spoken_san(san)}. Correct, and that finishes it. Puzzle solved."
            return f"{spoken_san(san)}. Good. They reply {spoken_san(reply_san)}. Keep going."
        # A game against Stockfish.
        self.board.push(mv)
        if self.board.is_game_over():
            return self._game_over(san)
        engine = await self._engine()
        import chess.engine  # noqa: PLC0415

        result = await engine.play(self.board, chess.engine.Limit(time=0.3))
        reply_san = self.board.san(result.move)
        self.board.push(result.move)
        self._show()
        if self.board.is_game_over():
            return f"You played {spoken_san(san)}. " + self._game_over(reply_san, mine=False)
        return f"I play {spoken_san(reply_san)}."

    def _game_over(self, last_san: str, mine: bool = True) -> str:
        outcome = self.board.outcome()
        self._show()
        self.board = None
        if outcome is None:
            return "Game over."
        if outcome.winner is None:
            return f"{spoken_san(last_san)}. It's a draw."
        won = outcome.winner == self.my_color
        return f"{spoken_san(last_san)}. " + ("You win. Well played." if won else "I win this one.")

    @tool("chess_hint", "A hint for the current chess puzzle or game.")
    async def chess_hint(self) -> str:
        if self.board is None:
            return "There's no chess game going."
        chess = _chess()
        if self.mode == "puzzle" and self.solution:
            mv = chess.Move.from_uci(self.solution[0])
            piece = chess.piece_name(self.board.piece_type_at(mv.from_square))
            return f"Look at your {piece} on {chess.square_name(mv.from_square)}."
        engine = await self._engine()
        import chess.engine  # noqa: PLC0415

        info = await engine.analyse(self.board, chess.engine.Limit(depth=14))
        best = info.get("pv", [None])[0]
        if best is None:
            return "I don't see anything special."
        piece = chess.piece_name(self.board.piece_type_at(best.from_square))
        return f"Think about your {piece} on {chess.square_name(best.from_square)}."

    @tool("chess_new_game", "Play a chess game against Rose by voice. color: white or black.",
          {"color": {"type": "string", "enum": ["white", "black"]}})
    async def chess_new_game(self, color: str = "white") -> str:
        chess = _chess()
        await self._engine()
        self.board, self.mode = chess.Board(), "game"
        self.my_color = color != "black"
        self._show()
        if not self.my_color:
            import chess.engine  # noqa: PLC0415

            result = await self.engine.play(self.board, chess.engine.Limit(time=0.3))
            san = self.board.san(result.move)
            self.board.push(result.move)
            self._show()
            return f"New game, you're black. I open with {spoken_san(san)}."
        return "New game. You're white, your move."

    @tool("chess_resign", "Stop the current chess puzzle or game.")
    async def chess_resign(self) -> str:
        self.board = None
        return "Okay, game stopped."

    # -- review ----------------------------------------------------------------
    @tool("chess_review_last_game", "Review the owner's last Lichess game and explain the biggest mistakes.")
    async def chess_review_last_game(self) -> str:
        chess = _chess()
        import chess.engine  # noqa: PLC0415
        import chess.pgn  # noqa: PLC0415
        import io  # noqa: PLC0415

        user = self.ctx.settings.get("chess", "lichess_user")
        if not user:
            return "Add your Lichess username in settings under chess first."
        headers = {"Accept": "application/x-ndjson"}
        token = self.ctx.settings.secret("LICHESS_TOKEN")
        if token:
            headers["Authorization"] = f"Bearer {token}"
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"https://lichess.org/api/games/user/{user}",
                            params={"max": 1, "pgnInJson": "true", "moves": "true"}, headers=headers)
            r.raise_for_status()
        line = r.text.strip().splitlines()[0] if r.text.strip() else ""
        if not line:
            return "I couldn't find any games on that account."
        data = json.loads(line)
        game = chess.pgn.read_game(io.StringIO(data["pgn"]))
        players = data.get("players", {})
        mine_white = str(players.get("white", {}).get("user", {}).get("name", "")).lower() == user.lower()
        engine = await self._engine()
        board = game.board()
        mistakes = []
        for mv in game.mainline_moves():
            mover_white = board.turn
            if mover_white == mine_white:
                before = await engine.analyse(board, chess.engine.Limit(depth=12))
                best = before.get("pv", [None])[0]
                score_before = before["score"].pov(mover_white).score(mate_score=10000)
                san = board.san(mv)
                best_san = board.san(best) if best else ""
                board.push(mv)
                after = await engine.analyse(board, chess.engine.Limit(depth=12))
                score_after = after["score"].pov(mover_white).score(mate_score=10000)
                drop = (score_before or 0) - (score_after or 0)
                if drop >= 150 and best_san and best_san != san:
                    mistakes.append({"move_no": board.fullmove_number - (0 if mover_white else 1), "played": san,
                                     "better": best_san, "loss": drop, "fen": board.fen()})
            else:
                board.push(mv)
        mistakes.sort(key=lambda m: -m["loss"])
        top = mistakes[:3]
        result = data.get("winner", "draw")
        outcome = "a draw" if result == "draw" else ("a win" if (result == "white") == mine_white else "a loss")
        if not top:
            return f"Your last game was {outcome}, and I found no big mistakes. Clean game."
        facts = "; ".join(f"move {m['move_no']}: you played {m['played']}, {m['better']} was better "
                          f"(about {m['loss'] // 100} pawns lost)" for m in top)
        if self.ctx.brain is not None:
            prompt = ("Explain these chess mistakes to a club player in plain spoken English, two short sentences "
                      "each, no notation symbols other than squares. Facts: " + facts)
            try:
                return f"Your last game was {outcome}. " + (await self.ctx.brain.complete(prompt)).strip()
            except Exception:  # noqa: BLE001
                pass
        return f"Your last game was {outcome}. Biggest mistakes: {facts}."
