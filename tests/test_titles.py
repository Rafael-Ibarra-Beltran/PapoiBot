from papoibot.titles import MAX_TITLE, clean, messages


def test_clean_takes_first_line_without_quotes_or_prefix():
    assert clean('\n\n"PEAK con amigos 🧗 | no nos caemos (mentira)"\nOtra línea') == "PEAK con amigos 🧗 | no nos caemos (mentira)"
    assert clean("**Título:** Subiendo la montaña") == "Subiendo la montaña"
    assert clean("- «Origin hasta que caiga»") == "Origin hasta que caiga"
    assert clean("Propuesta: Día de chill   y   charla") == "Día de chill y charla"


def test_clean_rejects_empty_or_too_long():
    assert clean("") is None and clean('  ""  ') is None
    assert clean("a" * MAX_TITLE) == "a" * MAX_TITLE
    assert clean("a" * (MAX_TITLE + 1)) is None


def test_messages_include_game_idea_and_examples():
    system, user = messages("PEAK", "speedrun con amigos", ["Título viejo 1", "Título viejo 2"])
    assert "140" in system["content"]
    assert "Juego: PEAK" in user["content"] and "speedrun con amigos" in user["content"]
    assert "- Título viejo 1" in user["content"]


def test_messages_without_game_or_examples():
    _, user = messages("", "", [])
    assert "Just Chatting" in user["content"] and "No hay títulos anteriores" in user["content"]
