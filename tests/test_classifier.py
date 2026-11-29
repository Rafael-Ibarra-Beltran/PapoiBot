import math
from pathlib import Path

import pytest
from conftest import FakeLLM

from papoibot.classifier import ChatLine, Classifier, ClassifyInput, build_system_prompt, build_user_prompt, compact
from papoibot.policy import NINGUNA, load_policy

POLICY = load_policy(Path(__file__).resolve().parent.parent / "policy.yaml")


async def test_confidence_sums_active_offences():
    llm = FakeLLM({
        "insulto": math.log(0.4), "odio": math.log(0.2), "juego": math.log(0.1),
        "groseria": math.log(0.1), NINGUNA: math.log(0.1), "basura": math.log(0.1),
    })
    clf = Classifier(POLICY, llm)
    await clf.setup()
    v = await clf.classify(ClassifyInput(author="a", text="x"))
    # "basura" no es etiqueta: se ignora y se renormaliza sobre las etiquetas (masa 0.9).
    # "groseria" está inactiva: cuenta como inocente, igual que "juego" y "ninguna".
    assert v.label == "insulto" and v.category == "insulto"
    assert v.confidence == pytest.approx(0.6 / 0.9)
    assert v.label_mass == pytest.approx(0.9)


async def test_no_label_mass_means_no_action():
    clf = Classifier(POLICY, FakeLLM({"basura": 0.0}))
    await clf.setup()
    v = await clf.classify(ClassifyInput(author="a", text="x"))
    assert v.confidence == 0 and v.label == NINGUNA and v.label_mass == 0


async def test_setup_rejects_ambiguous_labels():
    policy = POLICY.model_copy(deep=True)
    policy.categorias["spammer"] = policy.categorias["spam"].model_copy()
    with pytest.raises(ValueError, match="mismo token"):
        await Classifier(policy, FakeLLM({})).setup()


def test_inactive_categories_become_benign_labels():
    prompt = build_system_prompt(POLICY)
    benign_section = prompt.split("NO son infracción:")[1]
    assert "- groseria: Groserías o palabrotas" in benign_section
    assert "- juego:" in benign_section and "- insulto:" not in benign_section
    assert "groseria" in POLICY.labels and "groseria" not in POLICY.active
    assert POLICY.expected("groseria") == NINGUNA


def test_user_prompt_includes_context_and_evasion_hints():
    p = build_user_prompt(
        ClassifyInput(
            author="toxico",
            text="dejo",
            author_recent=["eres un", "pen"],
            channel_context=[ChatLine("luna", "hola")],
            reply_to=ChatLine("kevin", "qué tal"),
            game="Minecraft",
        )
    )
    assert "Juego actual: Minecraft" in p
    assert '[luna]: "hola"' in p
    assert 'responde a [kevin]' in p
    assert 'Fragmentos del autor unidos: "eres unpendejo"' in p
    assert p.rstrip().endswith('"eres unpendejo"')  # el objetivo va al final (caché del prefijo)


def test_timeouts_escalate():
    s = POLICY.strikes
    assert [s.timeout_for(n) for n in (1, 2, 3, 4, 9)] == [0, 60, 600, 3600, 3600]


class CountingLLM(FakeLLM):
    def __init__(self, trims=False):
        super().__init__()
        self.template_calls = 0
        self.trims = trims

    async def apply_template(self, messages):
        self.template_calls += 1
        if self.trims:  # una plantilla que transforma el texto: no se puede aplicar en el cliente
            return "<s>" + messages[0]["content"].upper() + "|" + messages[1]["content"] + "</s>"
        return "<s>" + messages[0]["content"] + "|" + messages[1]["content"] + "</s>"


async def test_local_template_saves_a_request_and_matches_server():
    llm = CountingLLM()
    clf = Classifier(POLICY, llm)
    await clf.setup()
    assert clf.local_template_active
    calls = llm.template_calls
    inp = ClassifyInput(author="a", text="eres un idiota", channel_context=[ChatLine("x", "hola")], game="Minecraft")
    await clf.classify(inp)
    assert llm.template_calls == calls  # sin /apply-template por mensaje
    msgs = clf.messages(inp)
    assert llm.prompts[-1] == await llm.apply_template(msgs)


async def test_falls_back_to_server_template_when_it_transforms_text():
    llm = CountingLLM(trims=True)
    clf = Classifier(POLICY, llm)
    await clf.setup()
    assert not clf.local_template_active
    calls = llm.template_calls
    await clf.classify(ClassifyInput(author="a", text="hola"))
    assert llm.template_calls == calls + 1


def test_compact_context_lines():
    marks = chr(0x336) + chr(0x337) + chr(0x338)
    assert compact("".join(c + marks for c in "hola")) == "".join(c + chr(0x336) for c in "hola")
    assert compact("qué buena jugada, campeón") == "qué buena jugada, campeón"  # los acentos se quedan
    assert compact("jajajajajaja") == "jaja"
    assert compact("🤡👽" * 200) == "🤡👽🤡👽"
    assert compact("𝐩𝐞𝐧𝐝𝐞𝐣𝐨") == "pendejo" and compact("ｐｅｎｄｅｊｏ") == "pendejo"
    assert len(compact("a b " * 300)) <= 200


def test_target_is_not_compacted():
    p = build_user_prompt(ClassifyInput(author="a", text="𝐩𝐞𝐧𝐝𝐞𝐣𝐨 jajajajaja", channel_context=[ChatLine("b", "jajajajaja")]))
    assert '"𝐩𝐞𝐧𝐝𝐞𝐣𝐨 jajajajaja"' in p and '[b]: "jaja"' in p
