"""The old fedbid database file keeps working after the rename to Bid Portal."""
from app import config


def test_default_database_falls_back_to_old_fedbid_file(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BASE_DIR", tmp_path)
    (tmp_path / "data").mkdir()
    assert config._default_database_path() == tmp_path / "data" / "bidportal.db"

    (tmp_path / "data" / "fedbid.db").write_bytes(b"")
    assert config._default_database_path() == tmp_path / "data" / "fedbid.db"

    (tmp_path / "data" / "bidportal.db").write_bytes(b"")
    assert config._default_database_path() == tmp_path / "data" / "bidportal.db"
