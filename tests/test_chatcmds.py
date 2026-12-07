import pytest

from papoibot.chatcmds import Cooldowns, cmd_name, hace, join_names, load_commands, render


def write(tmp_path, text):
    p = tmp_path / "comandos.yaml"
    p.write_text(text, encoding="utf-8")
    return p


def test_loads_commands_aliases_and_nicknames(tmp_path):
    f = load_commands(write(tmp_path, """
comandos:
  "!Discord":
    respuesta: "discord.gg/x"
    alias: [dc]
  reglas:
    respuesta: "sé amable"
    solo_mods: true
    cooldown_s: 30
nicknames:
  - juego: Minecraft
    alias: [MC]
    nick: MiNick
  - juego: VALORANT
    nick: ""
"""))
    assert f.commands["discord"] is f.commands["dc"] and f.commands["dc"].response == "discord.gg/x"
    assert f.commands["reglas"].mods_only and f.commands["reglas"].cooldown_s == 30
    assert f.names() == ["discord"] and f.names(mods=True) == ["discord", "reglas"]
    assert f.nickname("mc").nick == "MiNick" and f.nickname("minecraft").nick == "MiNick"
    assert f.nickname("VALORANT") is None  # sin nick: no se muestra


def test_missing_file_means_no_commands(tmp_path):
    assert load_commands(tmp_path / "no.yaml").commands == {}


@pytest.mark.parametrize("text", [
    "comandos:\n  uptime:\n    respuesta: x\n",  # integrado
    "comandos:\n  a:\n    respuesta: x\n    alias: [follow]\n",  # alias integrado
    "comandos:\n  a:\n    respuesta: x\n  b:\n    respuesta: y\n    alias: [a]\n",  # repetido
    "comandos:\n  a b:\n    respuesta: x\n",  # nombre con espacio
    "comandos:\n  a:\n    alias: [b]\n",  # sin respuesta
])
def test_invalid_files_raise(tmp_path, text):
    with pytest.raises(ValueError):
        load_commands(write(tmp_path, text))


def test_render_keeps_unknown_and_survives_broken_templates():
    assert render("hola {user}, {nada}", user="pepe") == "hola pepe, {nada}"
    assert render("roto {", user="pepe") == "roto {"
    assert render("{0} {a.b}", a=1) == "{0} {a.b}"


def test_join_names():
    assert join_names(["A"], 5) == "A"
    assert join_names(["A", "B", "C"], 5) == "A, B y C"
    assert join_names(list("ABCDEFG"), 5) == "A, B, C, D, E y 2 más"


@pytest.mark.parametrize("seconds,text", [
    (40, "40 s"), (600, "10 min"), (3600, "1 h"), (2 * 3600 + 13 * 60, "2 h 13 min"),
    (86400, "1 día"), (5 * 86400, "5 días"), (65 * 86400, "2 meses y 5 días"),
    (400 * 86400, "1 año y 1 mes"), (730 * 86400, "2 años"),
])
def test_hace(seconds, text):
    assert hace(seconds) == text


def test_cooldowns():
    t = [0.0]
    c = Cooldowns(clock=lambda: t[0])
    assert c.ready("a", 10) and not c.ready("a", 10) and c.ready("b", 10)
    t[0] = 10
    assert c.ready("a", 10)


def test_cmd_name():
    assert cmd_name(" !Discord ") == "discord"
