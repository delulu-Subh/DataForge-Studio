import sqlite3

from scripts.check_sqlite_integrity import verify_database


def test_sqlite_integrity_check_accepts_valid_database_read_only(tmp_path):
    database = tmp_path / "database with spaces.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("CREATE TABLE marker (value TEXT)")
        connection.execute("INSERT INTO marker(value) VALUES ('valid')")

    before = database.stat().st_size
    valid, message = verify_database(database)

    assert valid is True
    assert message == "ok"
    assert database.stat().st_size == before


def test_sqlite_integrity_check_rejects_corrupt_database(tmp_path):
    database = tmp_path / "corrupt.sqlite3"
    database.write_bytes(b"this is not a SQLite database")

    valid, message = verify_database(database)

    assert valid is False
    assert "failed" in message.lower()


def test_sqlite_integrity_check_does_not_create_missing_database(tmp_path):
    database = tmp_path / "missing.sqlite3"

    valid, message = verify_database(database)

    assert valid is False
    assert not database.exists()
    assert "does not exist" in message
