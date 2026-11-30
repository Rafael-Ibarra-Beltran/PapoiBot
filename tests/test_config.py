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


def test_categoria_section_and_obs_password(tmp_path, monkeypatch):
    monkeypatch.delenv("OBS_WEBSOCKET_PASSWORD", raising=False)
    (tmp_path / "config.toml").write_text(TOML + '[categoria]\nenabled = true\n[categoria.escenas]\n"Charlando" = "Just Chatting"\n')
    (tmp_path / ".env").write_text("OBS_WEBSOCKET_PASSWORD=secreto\n")
    c = load_config(tmp_path / "config.toml").categoria
    assert c.enabled and c.escenas == {"Charlando": "Just Chatting"} and c.obs_password == "secreto"


def test_example_config_is_valid():
    from pathlib import Path

    import tomllib

    from papoibot.config import Config

    data = tomllib.loads((Path(__file__).parent.parent / "config.example.toml").read_text())
    assert Config.model_validate(data).categoria.enabled is False
