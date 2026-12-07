"""Persist per-project conversations and reconcile durable subscription jobs on reconnect."""
import sqlite3
from bisect import bisect_right
from contextlib import closing
from pathlib import Path
from threading import RLock

from .studio import MAX_CHAT_BYTES, conversation_size


def skill_message(guidance, question):
    guidance = guidance[:16000]

    def message(prefix_length):
        text = f"Use this Director workflow for my request.\n\n{guidance[:prefix_length]}\n\nMy request:\n{question}"
        return {"role": "user", "content": text}

    prompt = message(len(guidance))
    if conversation_size([prompt]) <= MAX_CHAT_BYTES:
        return prompt

    # JSON escaping and UTF-8 can make the full guidance exceed the byte budget.
    # Keep the question intact and find the longest guidance prefix that fits.
    limit = bisect_right(range(len(guidance) + 1), MAX_CHAT_BYTES,
                         key=lambda length: conversation_size([message(length)]))
    return message(limit - 1)


class Conversations:
    def __init__(self, directory, studio, knowledge):
        self.db = directory / "chat.sqlite3"
        self.studio = studio
        self.knowledge = knowledge
        self.lock = RLock()
        self.skill_root = Path(__file__).resolve().parents[1] / "skills"
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS turns (
                seq INTEGER PRIMARY KEY, board TEXT NOT NULL, question TEXT NOT NULL,
                job TEXT NOT NULL, answer TEXT, error TEXT, host TEXT NOT NULL
            )""")
            db.commit()

    def skills(self):
        return [p.parent.name for p in sorted(self.skill_root.glob("*/SKILL.md"))]

    def thread(self, db, board):
        turns = []
        for seq, question, job, answer, error, host in db.execute(
                "SELECT seq,question,job,answer,error,host FROM turns WHERE board=? ORDER BY seq", (board,)).fetchall():
            if answer is None and error is None:
                state = self.studio.handle("GET", "/api/studio/jobs/" + job, {})["job"]
                if state["status"] == "completed":
                    answer = str(state.get("result", {}).get("answer", ""))[:200000]
                elif state["status"] in {"failed", "interrupted"}:
                    error = state.get("error") or "Chat was interrupted."
                if answer is not None or error:
                    db.execute("UPDATE turns SET answer=?, error=? WHERE seq=?", (answer, error, seq))
            turns.append(dict(question=question, job=job, answer=answer, error=error, host=host))
        return turns

    def handle(self, method, board, payload):
        self.studio.handle("GET", "/api/studio/boards/" + board, {})
        with self.lock, closing(sqlite3.connect(self.db)) as db, db:
            turns = self.thread(db, board)
            if method == "GET":
                return {"turns": turns}
            if method != "POST":
                raise ValueError("Expected a conversation message.")
            question = str(payload.get("question", "")).strip()
            if not question or len(question) > 10000:
                raise ValueError("Enter a question of up to 10,000 characters.")
            if turns and turns[-1]["answer"] is None and turns[-1]["error"] is None:
                raise ValueError("A response is on its way.")
            selected = payload.get("skill")
            latest = {"role": "user", "content": question}
            if selected:
                if not isinstance(selected, str) or len(selected) > 100:
                    raise ValueError("Choose an available production skill.")
                if selected in self.skills():
                    guidance = (self.skill_root / selected / "SKILL.md").read_text(encoding="utf-8")
                else:
                    if payload.get("confirm_private_skill") is not True:
                        raise ValueError("Confirm that the selected private skill’s instructions may be shared with your AI host.")
                    guidance = self.knowledge.private_skill_guidance(selected)
                latest = skill_message(guidance, question)
            messages = [latest]
            recent = [turn for turn in turns[-12:] if turn["answer"]]
            for turn in reversed(recent):
                candidate = [{"role": "user", "content": turn["question"][:3000]},
                             {"role": "assistant", "content": turn["answer"][:3000]}, *messages]
                if conversation_size(candidate) > MAX_CHAT_BYTES:
                    break
                messages = candidate
            host = payload.get("host", "codex")
            result = self.studio.handle("POST", "/api/studio/boards/" + board + "/chat",
                                        {"messages": messages, "host": host, "confirm": payload.get("confirm")})
            db.execute("INSERT INTO turns(board,question,job,host) VALUES (?,?,?,?)",
                       (board, question, result["job"]["id"], host))
            return {"turns": self.thread(db, board)}

