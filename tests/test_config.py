from papoibot.config import load_config

TOML = '[twitch]\nclient_id = "id"\nclient_secret = ""\nchannel = "canal"\n'


def test_secret_from_dotenv(tmp_path, monkeypatch):
    monkeypatch.delenv("TWITCH_CLIENT_SECRET", raising=False)
    (tmp_path / "config.toml").write_text(TOML)
    (tmp_path / ".env").write_text('# comentario\nTWITCH_CLIENT_SECRET="abc123"\n')
    assert load_config(tmp_path / "config.toml").twitch.client_secret == "abc123"


def test_env_var_wins_and_missing_dotenv_is_ok(tmp_path, monkeypatch):
    monkeypatch.delenv("TWITCH_CLIENT_SECRET", raising=False)
    (tmp_path / "config.toml").write_text(TOML)
    assert load_config(tmp_path / "config.toml").twitch.client_secret == ""
    monkeypatch.setenv("TWITCH_CLIENT_SECRET", "desde-entorno")
    assert load_config(tmp_path / "config.toml").twitch.client_secret == "desde-entorno"
