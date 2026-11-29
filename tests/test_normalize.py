import pytest

from papoibot.normalize import normalize


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("p3nd3j0", "pendejo"),
        ("p.e.n.d.e.j.o", "pendejo"),
        ("p e n d e j o", "pendejo"),
        ("i-d-i-o-t-a", "idiota"),
        ("реndejo", "pendejo"),  # р y е cirílicas
        ("puuuuuto", "puto"),
        ("pen​dejo", "pendejo"),
        ("𝐩𝐞𝐧𝐝𝐞𝐣𝐨", "pendejo"),
        ("ｐｅｎｄｅｊｏ", "pendejo"),
        ("ÍDIÓTA", "idiota"),
        ("p̷e̷n̷d̷e̷j̷o̷", "pendejo"),  # zalgo / tachado
        ("id!ota", "idiota"),
    ],
)
def test_reveals_evasions(raw, expected):
    assert normalize(raw).normalized == expected


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("año nuevo", "año nuevo"),
        ("tengo 100 diamantes", "tengo 100 diamantes"),
        ("hola!", "hola!"),
        ("camión", "camion"),
        ("GG wp", "gg wp"),
    ],
)
def test_keeps_normal_text(raw, expected):
    assert normalize(raw).normalized == expected


def test_changed_flag():
    assert not normalize("Hola  a todos").changed
    assert normalize("p3nd3j0").changed
