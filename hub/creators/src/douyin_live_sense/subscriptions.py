"""Persistent room subscriptions sharing audio storage and one ASR dispatcher."""

from .monitor import Monitor
from .source import normalize_room
from .storage import utc_now


class RoomStore:
    def __init__(self, store, room_id):
        self.parent, self.room_id = store, room_id

    def __getattr__(self, name):
        return getattr(self.parent, name)

    def guard(self):
        return dict(
            self.db.execute(
                "SELECT * FROM subscriptions WHERE room_id=?", (self.room_id,)
            ).fetchone()
        )

    def set_guard(self, room_id, enabled, error=None):
        with self.db:
            self.db.execute(
                "UPDATE subscriptions SET enabled=?,last_error=? WHERE room_id=?",
                (int(enabled), error, self.room_id),
            )

    def set_realtime(self, enabled):
        with self.db:
            self.db.execute(
                "UPDATE subscriptions SET realtime_analysis=? WHERE room_id=?",
                (int(enabled), self.room_id),
            )


class SubscriptionManager:
    def __init__(self, store, settings, primary):
        self.store, self.settings, self.primary = store, settings, primary
        self.monitors = {}
        self.analysis = None
        store.db.execute("""CREATE TABLE IF NOT EXISTS subscriptions (
            room_id TEXT PRIMARY KEY, name TEXT NOT NULL DEFAULT '',
            enabled INTEGER NOT NULL DEFAULT 0,
            realtime_analysis INTEGER NOT NULL DEFAULT 1,
            last_error TEXT, created_at TEXT NOT NULL)""")
        store.db.commit()

    async def restore(self):
        guard = self.store.guard()
        if guard["room_id"] and guard["room_id"] != "local":
            self.store.db.execute(
                "INSERT OR IGNORE INTO subscriptions VALUES (?,?,?,?,?,?)",
                (
                    guard["room_id"],
                    self.primary.anchor_name,
                    guard["enabled"],
                    guard["realtime_analysis"],
                    guard["last_error"],
                    utc_now(),
                ),
            )
            self.store.db.commit()
        for row in self.store.db.execute("SELECT * FROM subscriptions").fetchall():
            room = row["room_id"]
            if room == self.primary.room_id:
                monitor = self.primary
                monitor.store = RoomStore(self.store, room)
            else:
                monitor = Monitor(RoomStore(self.store, room), self.settings)
            self.monitors[room] = monitor
            if row["enabled"] and not monitor.enabled:
                await monitor.start(room, bool(row["realtime_analysis"]))
            elif not row["enabled"] and monitor.enabled:
                await monitor.stop()
        self.store.set_guard(None, False)

    def live_sessions(self):
        monitors = list(self.monitors.values())
        if self.primary not in monitors:
            monitors.append(self.primary)
        return {
            m.session["id"]
            for m in monitors
            if m.enabled and m.session and m.store.guard()["realtime_analysis"]
        }

    def list(self):
        result = []
        for row in self.store.db.execute(
            "SELECT * FROM subscriptions ORDER BY created_at"
        ).fetchall():
            item = dict(row)
            monitor = self.monitors.get(item["room_id"])
            item["monitor"] = monitor.status() if monitor else {"state": "stopped"}
            item["url"] = "https://live.douyin.com/" + item["room_id"]
            result.append(item)
        return result

    async def add(self, room, name="", enabled=True, realtime=True):
        room = normalize_room(room)
        if room in self.monitors:
            raise ValueError("该直播间已在订阅列表中。")
        with self.store.db:
            self.store.db.execute(
                "INSERT INTO subscriptions VALUES (?,?,?,?,NULL,?)",
                (room, name.strip(), 0, int(realtime), utc_now()),
            )
        self.monitors[room] = Monitor(RoomStore(self.store, room), self.settings)
        await self.update(room, name, enabled, realtime)
        return room

    async def update(self, room, name=None, enabled=None, realtime=None):
        monitor = self.monitors.get(room)
        if monitor is None:
            raise KeyError(room)
        if name is not None:
            with self.store.db:
                self.store.db.execute(
                    "UPDATE subscriptions SET name=? WHERE room_id=?", (name.strip(), room)
                )
        if enabled is False:
            saved_realtime = monitor.store.guard()["realtime_analysis"]
            previous = monitor.session
            await monitor.stop()
            monitor.store.set_realtime(saved_realtime)
            if previous and self.analysis:
                self.analysis.request(previous["id"])
        if realtime is not None:
            monitor.store.set_realtime(realtime)
        if enabled is True:
            await monitor.start(room, bool(monitor.store.guard()["realtime_analysis"]))
        if self.analysis:
            self.analysis.sync_live()

    async def remove(self, room):
        await self.update(room, enabled=False)
        del self.monitors[room]
        if monitor := (self.primary if self.primary.room_id == room else None):
            monitor.store = self.store
        with self.store.db:
            self.store.db.execute("DELETE FROM subscriptions WHERE room_id=?", (room,))
        # Do not resurrect a removed legacy subscription on restart.
        if self.store.guard()["room_id"] == room:
            self.store.set_guard(None, False)

    async def shutdown(self):
        for monitor in self.monitors.values():
            if monitor is not self.primary:
                await monitor.shutdown()
