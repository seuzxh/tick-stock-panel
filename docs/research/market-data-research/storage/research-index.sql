-- sqlite_master definitions from a fresh synthetic SnapshotStore.
-- sqlite_sequence is managed by SQLite and intentionally omitted.
CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE publication_events (sequence INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, dataset_id TEXT NOT NULL, version_id TEXT UNIQUE NOT NULL REFERENCES versions(version_id), recorded_at TEXT NOT NULL);

CREATE TABLE reader_refs (owner TEXT NOT NULL, snapshot_id TEXT NOT NULL, PRIMARY KEY(snapshot_id, owner), FOREIGN KEY(owner, snapshot_id) REFERENCES refs(owner, snapshot_id) ON DELETE CASCADE);

CREATE TABLE refs (owner TEXT NOT NULL, snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id), PRIMARY KEY(owner, snapshot_id));

CREATE TABLE snapshot_versions (snapshot_id TEXT NOT NULL REFERENCES snapshots(snapshot_id), version_id TEXT NOT NULL REFERENCES versions(version_id), PRIMARY KEY(snapshot_id, version_id));

CREATE TABLE snapshots (snapshot_id TEXT PRIMARY KEY, manifest TEXT NOT NULL);

CREATE TABLE versions (version_id TEXT PRIMARY KEY, dataset_id TEXT NOT NULL, manifest TEXT NOT NULL);

CREATE INDEX publication_dataset ON publication_events(dataset_id,sequence);

CREATE TRIGGER record_dataset_publication AFTER INSERT ON versions BEGIN INSERT INTO publication_events(event_id,dataset_id,version_id,recorded_at) VALUES(lower(hex(randomblob(16))),NEW.dataset_id,NEW.version_id,strftime('%Y-%m-%dT%H:%M:%fZ','now')); END;
