from sqlite3 import Connection


def seed_legacy_source(db: Connection, *, version: int = 2) -> None:
    db.executescript("""CREATE TABLE images(id INTEGER PRIMARY KEY,local_date TEXT,username TEXT,
            created_at TEXT,url TEXT,type TEXT,browsing_level INTEGER,width INTEGER,height INTEGER,
            base_model TEXT,stats TEXT,visual_hash TEXT);
        CREATE TABLE days(day TEXT PRIMARY KEY,complete INTEGER,start_utc TEXT,end_utc TEXT,content_rating TEXT);
        CREATE TABLE block_images(block_key TEXT,image_id INTEGER,PRIMARY KEY(block_key,image_id));
        CREATE TABLE archive_migrations(name TEXT PRIMARY KEY,completed_at TEXT);
        INSERT INTO images VALUES(1,'2024-11-03','FixtureArtist','2024-11-03T12:00:00Z',
            'https://image.civitai.com/fixture/a.png','image',1,100,200,'Pony','{}','fixture-hash');
        INSERT INTO days VALUES('2024-11-03',1,'2024-11-03T05:00:00Z','2024-11-04T06:00:00Z','Soft');
        INSERT INTO block_images VALUES('2024-11-03',1);
        INSERT INTO archive_migrations VALUES('local-date-block-memberships-v1','2024-11-07');""")
    assert version in (0, 2)
    if version == 2:
        db.execute("PRAGMA user_version=2")
    db.commit()
