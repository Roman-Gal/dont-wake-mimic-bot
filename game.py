"""Server-owned game rules shared by the preview and the Telegram bot."""
import json
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path

RISKS = (0, 12, 22, 35, 50, 65)
REWARDS = (15, 25, 40, 65, 100, 160)


def initial():
    return dict(v=0, step=0, gold=0, bank=0, best=0, rounds=0,
                status="playing", note="Перший замок безпечний. Далі — твій вибір.")


def snapshot(state):
    state = dict(state)
    playing = state["status"] == "playing"
    state["risk"] = RISKS[state["step"]] if playing else 0
    state["reward"] = REWARDS[state["step"]] if playing else 0
    return state


def transition(state, action, roll=secrets.randbelow):
    """One action per revision, including retries after a lost response."""
    if action == "s":
        return state
    parts = action.split(":")
    if len(parts) != 2 or parts[0] not in ("o", "b", "n"):
        raise ValueError("Невідома дія")
    try:
        version = int(parts[1])
    except ValueError:
        raise ValueError("Некоректна версія") from None
    if version != state["v"]:
        return state
    state = dict(state)
    move = parts[0]
    if move == "n":
        if state["status"] == "playing":
            return state
        state.update(step=0, gold=0, status="playing",
                     note="Нова скриня. Перший замок безпечний.")
    elif state["status"] != "playing":
        return state
    elif move == "b":
        if state["gold"] == 0:
            return state
        state.update(bank=state["bank"] + state["gold"],
                     best=max(state["best"], state["gold"]),
                     rounds=state["rounds"] + 1, status="banked",
                     note=f"Здобич врятовано! +{state['gold']} золота до сховища.")
    else:
        step = state["step"]
        if RISKS[step] and roll(100) < RISKS[step]:
            state.update(status="lost", rounds=state["rounds"] + 1,
                         note=f"Мімік прокинувся! Втрачено {state['gold']} золота. Сховище ціле.",
                         gold=0)
        else:
            gold = state["gold"] + REWARDS[step]
            state.update(step=step + 1, gold=gold,
                         note=f"Замок піддався. +{REWARDS[step]} золота. Ризикнеш ще?")
            if state["step"] == len(RISKS):
                state.update(status="cleared", bank=state["bank"] + gold,
                             best=max(state["best"], gold), rounds=state["rounds"] + 1,
                             note=f"Усі замки відкрито! {gold} золота вже у сховищі.")
    state["v"] += 1
    return state


class Store:
    def __init__(self, path):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS games "
                       "(id TEXT PRIMARY KEY, owner TEXT NOT NULL, state TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")

    def connect(self):
        return sqlite3.connect(self.path, timeout=5)

    def ensure(self, key, owner):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR IGNORE INTO games VALUES (?, ?, ?)",
                       (key, str(owner), json.dumps(initial(), ensure_ascii=False)))
        return self.act(key, owner, "s")

    def act(self, key, owner, action, roll=secrets.randbelow):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT owner, state FROM games WHERE id=?", (key,)).fetchone()
            if row is None or row[0] != str(owner):
                raise PermissionError("Ця скриня належить іншому гравцю")
            old = json.loads(row[1])
            new = transition(old, action, roll)
            if new != old:
                db.execute("UPDATE games SET state=? WHERE id=?",
                           (json.dumps(new, ensure_ascii=False), key))
            return snapshot(new)

    def get_meta(self, key, default=None):
        with closing(self.connect()) as db:
            row = db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
            return row[0] if row else default

    def set_meta(self, key, value):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, str(value)))
