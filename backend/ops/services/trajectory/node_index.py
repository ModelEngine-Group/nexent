# Copyright (c) 2025-2026 Huawei Technologies Co., Ltd. All rights reserved.
"""Disk-backed working tree and immutable, position-addressable snapshot pages."""

from collections.abc import MutableMapping

from nexent.monitor.trajectory.reader import READ_CHECKPOINT

from .pre_call import PRE_CALL
from .primitives import finite_number
from .span_index import decode, encode, index_errors


class Aliases:
    def __init__(self, db):
        self.db = db

    def record(self, key, identity, span, attrs):
        # Keep only timing, diagnostic and comparison metadata for the remaining passes.
        fields = {name: str(span[name]) for name in ("name", "traceId") if name in span}
        for name in ("startTimeUnixNano", "endTimeUnixNano"):
            value = span.get(name)
            fields[name] = str(value) if isinstance(value, str) else value
        keep = (
            "nexent.trajectory.root", "nexent.logical_request_id", "nexent.diagnostic_code",
            "nexent.missing_fields", "tool.name", "nexent.terminal.error_category",
            "nexent.attempt_id", "input.truncated", "output.truncated",
            "nexent.tool.input.sha256", "nexent.tool.output.sha256",
            "nexent.terminal.request_id", "nexent.terminal.diagnostic_code",
        )
        diagnostic = {name: attrs[name] for name in keep if name in attrs}
        started = finite_number(fields.get("startTimeUnixNano"), integer=True) or 0
        self.db.execute("INSERT INTO links VALUES (?,?,?,?)", (key, identity, encode([fields, diagnostic]), started))

    def ordered(self):
        for key, payload in self.db.execute("SELECT key,payload FROM links ORDER BY started, rowid"):
            yield key, decode(payload)

    def get(self, key, default=None):
        row = self.db.execute("SELECT alias FROM links WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def __getitem__(self, key):
        return self.get(key)


class NodeIndex(MutableMapping):
    """Keep scalar graph edges separate from immutable node bodies and diagnostics.

    Values are snapshots. Callers explicitly store edits, including nested edits.
    No cursor is kept across a mutation of its own ordering key.
    """

    def __init__(self, storage, check):
        self.storage = storage
        self.db = storage.db
        self.check = check
        self.aliases = Aliases(self.db)
        self.has_executors = self.has_rejections = self.has_context = self.has_sandbox = False
        self.db.executescript("""
            CREATE TABLE links (key TEXT UNIQUE, alias TEXT, payload BLOB, started INTEGER);
            CREATE TABLE folded (id TEXT PRIMARY KEY);
            CREATE TABLE nodes (
                id TEXT UNIQUE, parent TEXT, kind TEXT, started TEXT, pre_call INTEGER,
                payload BLOB, children INTEGER DEFAULT 0, aggregated INTEGER DEFAULT 0
            );
            CREATE INDEX children_by_parent ON nodes(parent);
        """)

    def __len__(self):
        return self.db.execute("SELECT count(*) FROM nodes").fetchone()[0]

    def __iter__(self):
        for key, in self.db.execute("SELECT id FROM nodes ORDER BY rowid"):
            yield key

    def __contains__(self, key):
        return self.db.execute("SELECT 1 FROM nodes WHERE id=?", (key,)).fetchone() is not None

    def __delitem__(self, key):
        self.db.execute("INSERT INTO folded(id) VALUES (?)", (key,))
        self.db.execute("DELETE FROM nodes WHERE id=?", (key,))

    def observe(self, node):
        kind = node["kind"]
        self.has_context |= kind == "context"
        self.has_executors |= kind == "tool" and node["attributes"].get("nexent.tool.is_executor") is True
        self.has_rejections |= kind in ("agent", "phase") and node["status"] in ("failed", "error")
        self.has_sandbox |= kind == "phase" and node["name"] in {"agent.sandbox.warmup", "agent.sandbox.workspace"}

    def __setitem__(self, key, node):
        self.check()
        self.db.execute("""
            INSERT INTO nodes(id,parent,kind,started,pre_call,payload) VALUES (?,?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                parent=excluded.parent, kind=excluded.kind, payload=excluded.payload
        """, (key, node["parent_id"], node["kind"], (node["started_at"] or "").removesuffix("Z"),
              node["name"] == PRE_CALL, encode(node)))

    def __getitem__(self, key):
        self.check()
        row = self.db.execute("SELECT payload,parent FROM nodes WHERE id=?", (key,)).fetchone()
        if not row:
            raise KeyError(key)
        node = decode(row[0])
        node["parent_id"] = row[1]
        return node

    def items(self):
        for value, parent in self.db.execute("SELECT payload,parent FROM nodes ORDER BY rowid"):
            self.check()
            node = decode(value)
            node["parent_id"] = parent
            yield node["id"], node

    def values(self):
        for _, node in self.items():
            yield node

    def children(self, key):
        for child, in self.db.execute("SELECT id FROM nodes WHERE parent=?", (key,)):
            yield child

    def reparent(self, identity, parent):
        self.db.execute("UPDATE nodes SET parent=? WHERE id=?", (parent, identity))

    def resolve_parents(self):
        self.db.execute("DELETE FROM nodes WHERE kind='context'")
        roots = self.db.execute("SELECT id FROM nodes WHERE parent IS NULL OR parent='' LIMIT 2").fetchall()
        missing = False
        orphans = self.db.execute("""
            SELECT id FROM nodes n WHERE parent IS NOT NULL AND parent!=''
            AND NOT EXISTS (SELECT 1 FROM nodes p WHERE p.id=n.parent)
        """)
        for ordinal, (identity,) in enumerate(orphans):
            if ordinal % 256 == 0:
                yield READ_CHECKPOINT
            node = self[identity]
            node["attributes"]["missing_parent"] = missing = True
            self.db.execute("UPDATE nodes SET payload=? WHERE id=?", (encode(node), identity))
        return [r[0] for r in roots], missing

    def completed(self, identity):
        return self.db.execute("SELECT aggregated FROM nodes WHERE id=?", (identity,)).fetchone()[0]

    def save_totals(self, node):
        self.db.execute("UPDATE nodes SET aggregated=1,payload=? WHERE id=?", (encode(node), node["id"]))

    def finish(self, root):
        """Materialize sort positions once, including deterministic ties and synthetic phases."""
        self.db.executescript("""
            DROP TABLE links;
            CREATE TABLE pages (position INTEGER PRIMARY KEY, id TEXT UNIQUE);
        """)
        self.db.execute("""
            INSERT INTO pages(id)
            SELECT id FROM nodes ORDER BY started, id IS NOT ?, pre_call DESC, id
        """, (root,))
        yield READ_CHECKPOINT
        self.db.execute("UPDATE nodes SET children=(SELECT count(*) FROM nodes c WHERE c.parent=nodes.id)")
        self.db.commit()
        self.db.execute("PRAGMA query_only=ON")
        return SnapshotIndex(self.storage, len(self))


class SnapshotIndex:
    """An immutable read-only result shared by requests with the same authorized file stamp."""

    def __init__(self, storage, count):
        self.storage = storage
        self.count = count

    def __len__(self):
        return self.count

    def _one(self, sql, key):
        with self.storage.lock, index_errors():
            return self.storage.db.execute(sql, (key,)).fetchone()

    def was_folded(self, identity):
        return self._one("SELECT 1 FROM folded WHERE id=?", identity) is not None

    def position_of(self, identity):
        row = self._one("SELECT position FROM pages WHERE id=?", identity)
        return row[0] - 1 if row else None

    def by_id(self, identity):
        row = self._one("SELECT payload,parent,children FROM nodes WHERE id=?", identity)
        return self._node(row) if row else None

    @staticmethod
    def _node(row):
        node = decode(row[0])
        node["parent_id"], node["direct_child_count"] = row[1:]
        return node

    def __getitem__(self, position):
        row = self._one("""
            SELECT n.payload,n.parent,n.children FROM pages p JOIN nodes n ON p.id=n.id
            WHERE p.position=?
        """, position + 1)
        if not row:
            raise IndexError(position)
        return self._node(row)
