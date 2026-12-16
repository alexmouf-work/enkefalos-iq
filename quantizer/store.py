"""Enkefalos IQ's own data: chats, messages, projects, memory and workspaces, in one SQLite file."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, instructions TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chats (
  id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE SET NULL,
  title TEXT NOT NULL DEFAULT '', model TEXT NOT NULL DEFAULT '',
  inside TEXT NOT NULL DEFAULT 'allow', outside TEXT NOT NULL DEFAULT 'ask', grants TEXT NOT NULL DEFAULT '',
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  role TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', reasoning TEXT NOT NULL DEFAULT '',
  tool_calls TEXT NOT NULL DEFAULT '', tool_call_id TEXT NOT NULL DEFAULT '', name TEXT NOT NULL DEFAULT '',
  attachments TEXT NOT NULL DEFAULT '', meta TEXT NOT NULL DEFAULT '', created REAL NOT NULL);
CREATE INDEX IF NOT EXISTS messages_chat ON messages(chat_id, id);
CREATE TABLE IF NOT EXISTS memories (
  id INTEGER PRIMARY KEY AUTOINCREMENT, text TEXT NOT NULL,
  project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, chat_id TEXT,
  created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS repos (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, url TEXT NOT NULL DEFAULT '', path TEXT NOT NULL,
  managed INTEGER NOT NULL DEFAULT 0, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS chat_repos (
  chat_id TEXT NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
  repo_id TEXT NOT NULL REFERENCES repos(id) ON DELETE CASCADE, PRIMARY KEY (chat_id, repo_id));
CREATE TABLE IF NOT EXISTS project_repos (
  project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
  repo_id TEXT NOT NULL REFERENCES repos(id) ON DELETE CASCADE, PRIMARY KEY (project_id, repo_id));
"""

FTS = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(content, content='messages', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages WHEN new.role IN ('user','assistant') BEGIN
  INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages WHEN old.role IN ('user','assistant') BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content); END;
CREATE TRIGGER IF NOT EXISTS messages_au AFTER UPDATE OF content ON messages WHEN old.role IN ('user','assistant') BEGIN
  INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, old.content);
  INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content); END;
"""

JSON_FIELDS = ("tool_calls", "attachments", "meta")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


class Store:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys = ON")
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.executescript(SCHEMA)
        try:
            self.db.executescript(FTS)
            self.fts = True
        except sqlite3.OperationalError:  # a Python built without FTS5: search falls back to LIKE
            self.fts = False

    def close(self) -> None:
        with self.lock:
            self.db.close()

    # ---- plumbing ---------------------------------------------------------------------------------

    def _all(self, sql: str, args=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def _one(self, sql: str, args=()) -> dict | None:
        with self.lock:
            r = self.db.execute(sql, args).fetchone()
        return dict(r) if r else None

    def _run(self, sql: str, args=()) -> int:
        with self.lock:
            return self.db.execute(sql, args).lastrowid

    # ---- projects ---------------------------------------------------------------------------------

    def projects(self) -> list[dict]:
        return self._all("""SELECT p.*, (SELECT COUNT(*) FROM chats c WHERE c.project_id = p.id) AS chats
                            FROM projects p ORDER BY p.updated DESC""")

    def project(self, pid: str) -> dict | None:
        p = self._one("SELECT * FROM projects WHERE id = ?", (pid,))
        if p:
            p["repos"] = self._all("""SELECT r.* FROM repos r JOIN project_repos pr ON pr.repo_id = r.id
                                      WHERE pr.project_id = ? ORDER BY r.name""", (pid,))
        return p

    def create_project(self, name: str, instructions: str = "") -> dict:
        pid, now = new_id(), time.time()
        self._run("INSERT INTO projects VALUES (?,?,?,?,?)", (pid, name.strip() or "Untitled project",
                                                               instructions, now, now))
        return self.project(pid)

    def update_project(self, pid: str, **fields) -> dict | None:
        for k in ("name", "instructions"):
            if k in fields and fields[k] is not None:
                self._run(f"UPDATE projects SET {k} = ?, updated = ? WHERE id = ?", (str(fields[k]), time.time(), pid))
        return self.project(pid)

    def delete_project(self, pid: str) -> None:
        self._run("DELETE FROM projects WHERE id = ?", (pid,))

    # ---- chats ------------------------------------------------------------------------------------

    def chats(self, project_id: str | None = None, limit: int = 200) -> list[dict]:
        if project_id:
            return self._all("SELECT * FROM chats WHERE project_id = ? ORDER BY updated DESC LIMIT ?",
                             (project_id, limit))
        return self._all("SELECT * FROM chats ORDER BY updated DESC LIMIT ?", (limit,))

    def chat(self, cid: str) -> dict | None:
        c = self._one("SELECT * FROM chats WHERE id = ?", (cid,))
        if c:
            c["grants"] = json.loads(c["grants"]) if c["grants"] else []
            c["repos"] = self._all("""SELECT r.* FROM repos r JOIN chat_repos cr ON cr.repo_id = r.id
                                      WHERE cr.chat_id = ? ORDER BY r.name""", (cid,))
        return c

    def create_chat(self, project_id: str | None = None, model: str = "") -> dict:
        cid, now = new_id(), time.time()
        self._run("INSERT INTO chats (id, project_id, model, created, updated) VALUES (?,?,?,?,?)",
                  (cid, project_id or None, model, now, now))
        return self.chat(cid)

    def update_chat(self, cid: str, **fields) -> dict | None:
        allowed = {"title", "model", "project_id", "inside", "outside", "grants"}
        for k, v in fields.items():
            if k == "grants":
                v = json.dumps(sorted(set(v or [])))
            if k in allowed:
                self._run(f"UPDATE chats SET {k} = ? WHERE id = ?", (v, cid))
        return self.chat(cid)

    def touch_chat(self, cid: str) -> None:
        self._run("UPDATE chats SET updated = ? WHERE id = ?", (time.time(), cid))

    def delete_chat(self, cid: str) -> None:
        self._run("DELETE FROM chats WHERE id = ?", (cid,))

    def set_chat_repos(self, cid: str, repo_ids: list[str]) -> None:
        with self.lock:
            self._run("DELETE FROM chat_repos WHERE chat_id = ?", (cid,))
            for r in repo_ids:
                self._run("INSERT OR IGNORE INTO chat_repos VALUES (?, ?)", (cid, r))

    def set_project_repos(self, pid: str, repo_ids: list[str]) -> None:
        with self.lock:
            self._run("DELETE FROM project_repos WHERE project_id = ?", (pid,))
            for r in repo_ids:
                self._run("INSERT OR IGNORE INTO project_repos VALUES (?, ?)", (pid, r))

    def workspaces(self, cid: str) -> list[dict]:
        """The chat's repositories and folders, then its project's."""
        c = self.chat(cid)
        if not c:
            return []
        out = {r["id"]: r for r in c["repos"]}
        if c["project_id"]:
            p = self.project(c["project_id"])
            for r in (p["repos"] if p else []):
                out.setdefault(r["id"], r)
        return list(out.values())

    # ---- messages ---------------------------------------------------------------------------------

    @staticmethod
    def _decode(m: dict) -> dict:
        for k in JSON_FIELDS:
            m[k] = json.loads(m[k]) if m.get(k) else ([] if k != "meta" else {})
        return m

    def messages(self, cid: str) -> list[dict]:
        return [self._decode(m) for m in self._all("SELECT * FROM messages WHERE chat_id = ? ORDER BY id", (cid,))]

    def message(self, mid: int) -> dict | None:
        m = self._one("SELECT * FROM messages WHERE id = ?", (mid,))
        return self._decode(m) if m else None

    def add_message(self, cid: str, role: str, content: str = "", **fields) -> dict:
        cols = {"chat_id": cid, "role": role, "content": content, "created": time.time()}
        for k in ("reasoning", "tool_call_id", "name"):
            if fields.get(k):
                cols[k] = fields[k]
        for k in JSON_FIELDS:
            if fields.get(k):
                cols[k] = json.dumps(fields[k])
        mid = self._run(f"INSERT INTO messages ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                        tuple(cols.values()))
        self.touch_chat(cid)
        return self.message(mid)

    def update_message(self, mid: int, **fields) -> None:
        for k, v in fields.items():
            if k in JSON_FIELDS:
                v = json.dumps(v) if v else ""
            if k in ("content", "reasoning", "tool_calls", "attachments", "meta", "name"):
                self._run(f"UPDATE messages SET {k} = ? WHERE id = ?", (v, mid))

    def delete_messages_from(self, cid: str, mid: int) -> None:
        self._run("DELETE FROM messages WHERE chat_id = ? AND id >= ?", (cid, mid))

    # ---- search over past chats -------------------------------------------------------------------

    def search(self, query: str, limit: int = 8, exclude: str | None = None) -> list[dict]:
        """Chats whose messages match, best first, with a short piece of the matching text."""
        query = query.strip()
        if not query:
            return []
        rows: list[dict] = []
        if self.fts:
            terms = " OR ".join('"' + t.replace('"', '""') + '"' for t in query.split() if t)
            try:
                rows = self._all(
                    """SELECT m.chat_id, m.id AS message_id, m.role, c.title, c.updated,
                              snippet(messages_fts, 0, '[', ']', '…', 18) AS snippet, bm25(messages_fts) AS rank
                       FROM messages_fts JOIN messages m ON m.id = messages_fts.rowid JOIN chats c ON c.id = m.chat_id
                       WHERE messages_fts MATCH ? ORDER BY rank LIMIT 200""", (terms,))
            except sqlite3.OperationalError:
                rows = []
        if not rows:
            like = f"%{query}%"
            rows = self._all("""SELECT m.chat_id, m.id AS message_id, m.role, c.title, c.updated,
                                       substr(m.content, max(1, instr(lower(m.content), lower(?)) - 60), 160) AS snippet
                                FROM messages m JOIN chats c ON c.id = m.chat_id
                                WHERE m.role IN ('user','assistant') AND m.content LIKE ? ORDER BY c.updated DESC LIMIT 200""",
                             (query, like))
        seen: dict[str, dict] = {}
        for r in rows:
            if r["chat_id"] == exclude or r["chat_id"] in seen:
                continue
            seen[r["chat_id"]] = r
            if len(seen) >= limit:
                break
        return list(seen.values())

    # ---- memory -----------------------------------------------------------------------------------

    def memories(self, project_id: str | None = None, everything: bool = False) -> list[dict]:
        if everything:
            return self._all("""SELECT m.*, p.name AS project FROM memories m LEFT JOIN projects p ON p.id = m.project_id
                                ORDER BY m.updated DESC""")
        return self._all("SELECT * FROM memories WHERE project_id IS NULL OR project_id = ? ORDER BY id",
                         (project_id or "",))

    def add_memory(self, text: str, project_id: str | None = None, chat_id: str | None = None) -> dict:
        now = time.time()
        mid = self._run("INSERT INTO memories (text, project_id, chat_id, created, updated) VALUES (?,?,?,?,?)",
                        (text.strip(), project_id, chat_id, now, now))
        return self._one("SELECT * FROM memories WHERE id = ?", (mid,))

    def update_memory(self, mid: int, text: str) -> bool:
        with self.lock:
            n = self.db.execute("UPDATE memories SET text = ?, updated = ? WHERE id = ?",
                                (text.strip(), time.time(), mid)).rowcount
        return n > 0

    def delete_memory(self, mid: int) -> bool:
        with self.lock:
            return self.db.execute("DELETE FROM memories WHERE id = ?", (mid,)).rowcount > 0

    # ---- repositories and folders -----------------------------------------------------------------

    def repos(self) -> list[dict]:
        return self._all("SELECT * FROM repos ORDER BY updated DESC")

    def repo(self, rid: str) -> dict | None:
        return self._one("SELECT * FROM repos WHERE id = ?", (rid,))

    def add_repo(self, name: str, path: str, url: str = "", managed: bool = False) -> dict:
        existing = self._one("SELECT * FROM repos WHERE path = ?", (path,))
        if existing:
            return existing
        rid, now = new_id(), time.time()
        self._run("INSERT INTO repos VALUES (?,?,?,?,?,?,?)", (rid, name, url, path, int(managed), now, now))
        return self.repo(rid)

    def touch_repo(self, rid: str) -> None:
        self._run("UPDATE repos SET updated = ? WHERE id = ?", (time.time(), rid))

    def delete_repo(self, rid: str) -> None:
        self._run("DELETE FROM repos WHERE id = ?", (rid,))
