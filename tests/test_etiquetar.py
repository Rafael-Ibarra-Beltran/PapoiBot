import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("etiquetar", ROOT / "scripts" / "etiquetar.py")
etiquetar = importlib.util.module_from_spec(spec)
spec.loader.exec_module(etiquetar)


def verdict(i, accion, conf, texto="hola"):
    return {"t": "veredicto", "id": f"id{i:08d}", "login": "pepegamer", "texto": texto, "categoria": "insulto",
            "conf": conf, "accion": accion, "sombra": True, "contexto": [["canal_demo", "hola @pepegamer"]],
            "previos": [], "responde_a": None, "juego": "Minecraft"}


def test_queue_puts_flagged_first_and_skips_labeled():
    recs = [verdict(1, "nada", 0.01), verdict(2, "aviso", 0.6), verdict(3, "borrar", 0.9), verdict(4, "borrar", 0.99),
            {"t": "msg", "id": "x"}, {"t": "veredicto", "id": "y", "accion": "sin_revisar"}]
    q = etiquetar.queue(recs, seen={"id00000004"}, sample=10)
    assert [r["id"] for r in q] == ["id00000003", "id00000002", "id00000001"]
    assert etiquetar.queue(recs, seen=set(), sample=0)[-1]["accion"] == "aviso"


def test_example_is_anonymized_and_traceable(tmp_path):
    ex = etiquetar.to_example(verdict(1, "borrar", 0.9, "eres un idiota @canal_demo"), "insulto", "canal_demo")
    assert ex["autor"] == "viewer1" and ex["texto"] == "eres un idiota @streamer"
    assert ex["contexto"] == [["streamer", "hola @viewer1"]] and ex["fuente"] == "id00000001"
    f = tmp_path / "d.jsonl"
    f.write_text(json.dumps(ex) + "\n")
    assert etiquetar.already_labeled([f, tmp_path / "no-existe.jsonl"]) == {"id00000001"}
