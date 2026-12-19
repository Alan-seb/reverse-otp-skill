"""All checks run in the same SQLite write transaction as the operation."""
SCHEMA = """
CREATE TABLE IF NOT EXISTS hits (bucket TEXT, at INTEGER);
CREATE INDEX IF NOT EXISTS bucket_time ON hits(bucket,at);
CREATE INDEX IF NOT EXISTS hit_time ON hits(at);
CREATE TABLE IF NOT EXISTS reserved (tag TEXT PRIMARY KEY, until INTEGER);
CREATE INDEX IF NOT EXISTS reserved_time ON reserved(until);
"""


class RateLimited(Exception):
    pass


def admit(db, now, *limits):
    db.execute("DELETE FROM hits WHERE at<=?", (now - 3600,))
    for bucket, cap, seconds in limits:
        count = db.execute("SELECT COUNT(*) FROM hits WHERE bucket=? AND at>?",
                           (bucket, now - seconds)).fetchone()[0]
        if count >= cap:
            return False
    db.executemany("INSERT INTO hits VALUES (?,?)", [(key, now) for key, _, _ in limits])
    return True


def create(db, now, phone, ip):
    if not admit(db, now, ("start:" + phone, 3, 3600), ("ip:" + ip, 30, 3600)):
        raise RateLimited("Session rate limit reached")


def sender(db, now, actor):
    return admit(db, now, ("sender:" + actor, 20, 60))


def number(db, now, phone):
    return admit(db, now, ("number:" + phone, 10, 60))
