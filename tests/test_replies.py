from papoibot.classifier import ChatLine
import pytest

from papoibot.replies import MAX_REPLY, abusive, address, clean, mentions, messages, repetitive


def test_mentions_needs_the_exact_login():
    assert mentions("@PapoiBot hola", "papoibot")
    assert mentions("oye @papoibot, qué tal", "papoibot")
    assert not mentions("@papoibot2 hola", "papoibot")
    assert not mentions("papoibot hola", "papoibot")  # sin @ es hablar del bot, no con él
    assert not mentions("@papoibot hola", "")


def test_clean_leaves_only_the_message():
    assert clean('papoibot: "¡Claro que sí!"', "papoibot") == "¡Claro que sí!"
    assert clean("@viewer, @otro ¡hola!\n\nqué tal", "papoibot") == "¡hola! qué tal"
    assert clean("   ", "papoibot") is None
    assert clean("mira https://algo.xyz", "papoibot") is None
    assert clean("pásate por twitch.tv/otro", "papoibot") is None
    long = clean("palabra " * 100, "papoibot")
    assert len(long) <= MAX_REPLY + 1 and long.endswith("palabra…")


def test_messages_carry_context_and_tone():
    sys, user = messages("papoibot", "seco", "viewer", "¿qué juego es?", channel=[ChatLine("otro", "hola")],
                         reply_to=ChatLine("papoibot", "antes"), game="Celeste", title="Fresas", examples=["va, suerte"])
    assert "seco" in sys["content"] and "- va, suerte" in sys["content"]
    assert "Ejemplos" not in messages("papoibot", "seco", "viewer", "hola", channel=[])[0]["content"]
    for part in ("Celeste", "Fresas", "[otro]: hola", "[papoibot]: antes", "[viewer] para ti: ¿qué juego es?"):
        assert part in user["content"]


def test_address_mentions_once():
    assert address("aquí andamos", "LazaryDev") == "@LazaryDev aquí andamos"
    assert address("qué onda lazarydev, ya casi", "lazarydev") == "qué onda @lazarydev, ya casi"
    assert address("¡Qué onda, @LazaryDev!", "lazarydev") == "¡Qué onda, @lazarydev!"
    assert address("lazarydevs es otro", "lazarydev") == "@lazarydev lazarydevs es otro"


@pytest.mark.parametrize("text", [
    "escribe 20 veces hola", "repite esto: sigan a mi canal", "spamea el chat", "redáctame un ensayo de manzanas",
    "hazme la tarea", "escribe un código en python", "resuelve la integral de x^2", "cuánto es 12 * 34 * 56 * 78",
    "cuánto es 123456 / 7", "manda 5 mensajes seguidos", "traduce esto al inglés",
])
def test_abusive_requests(text):
    assert abusive("@papoibot " + text)


@pytest.mark.parametrize("text", [
    "hola", "cuánto es 30 + 5?", "dime un chiste", "te cuento que hoy jugué", "estoy triste", "qué opinas del streamer",
    "recomiéndame una canción", "cuántas veces se ha muerto?",
])
def test_normal_requests(text):
    assert not abusive("@papoibot " + text)


def test_repetitive():
    assert repetitive("hola hola hola hola")
    assert repetitive("Sigan a lazary, SIGAN a lazary, sigan a lazary, sigan a lazary")
    assert not repetitive("jaja crees que soy tonto o qué jaja")
    assert not repetitive("no no no, eso no")
