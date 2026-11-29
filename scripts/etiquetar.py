"""Etiqueta mensajes reales del registro del chat y los añade, anonimizados, a eval/dataset.jsonl.

Uso:
    uv run python scripts/etiquetar.py                         # todos los días de logs/chat/
    uv run python scripts/etiquetar.py logs/chat/2026-11-29.jsonl --muestra 50

Primero salen los mensajes que el bot borró o avisó (en sombra o de verdad) y después una muestra
al azar de los que dejó pasar, para encontrar insultos que se le escapan. Al final dice cuántos
borrados en sombra fueron injustos: es el criterio para quitar el modo sombra.
"""

from __future__ import annotations

import argparse
import json
import random
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from papoibot.anon import anonymize_example  # noqa: E402
from papoibot.policy import NINGUNA, load_policy  # noqa: E402


def read(paths: list[Path]) -> list[dict]:
    recs = []
    for p in paths:
        for line in p.read_text(encoding="utf-8").splitlines():
            if line.strip():
                recs.append(json.loads(line))
    return recs


def already_labeled(paths: list[Path]) -> set[str]:
    seen = set()
    for p in paths:
        if p.exists():
            for line in p.read_text(encoding="utf-8").splitlines():
                if line.strip() and (src := json.loads(line).get("fuente")):
                    seen.add(src)
    return seen


def to_example(r: dict, label: str, streamer: str | None) -> dict:
    """Veredicto del registro → ejemplo de eval/dataset.jsonl, anonimizado."""
    ex = {
        "id": f"real-{r['id'][:8]}", "juego": r.get("juego"), "autor": r["login"], "categoria": label,
        "texto": r["texto"], "contexto": r.get("contexto") or [], "previos": r.get("previos") or [],
        "responde_a": r.get("responde_a"), "fuente": r["id"],
    }
    return anonymize_example(ex, streamer=streamer)


def queue(recs: list[dict], seen: set[str], sample: int, seed: int = 0) -> list[dict]:
    verdicts = [r for r in recs if r.get("t") == "veredicto" and "conf" in r and r["id"] not in seen]
    flagged = [r for r in verdicts if r["accion"] in ("borrar", "aviso", "borrar_fallido")]
    flagged.sort(key=lambda r: (r["accion"] != "borrar", -r["conf"]))
    passed = [r for r in verdicts if r["accion"] == "nada"]
    random.Random(seed).shuffle(passed)
    return flagged + passed[:sample]


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("logs", nargs="*", type=Path, help="archivos de logs/chat/ (por defecto todos)")
    p.add_argument("--muestra", type=int, default=30, help="mensajes que el bot dejó pasar a revisar")
    p.add_argument("--dataset", type=Path, default=ROOT / "eval" / "dataset.jsonl")
    p.add_argument("--policy", type=Path, default=ROOT / "policy.yaml")
    p.add_argument("--canal", help="login del canal, para anonimizarlo como 'streamer'")
    args = p.parse_args()

    policy = load_policy(args.policy)
    labels = policy.labels
    logs = args.logs or sorted((ROOT / "logs" / "chat").glob("*.jsonl"))
    if not logs:
        sys.exit("no hay registros en logs/chat/: arranca el bot en un stream primero")
    channel = args.canal
    if channel is None and (cfg := ROOT / "config.toml").exists():
        import tomllib
        channel = tomllib.loads(cfg.read_text(encoding="utf-8")).get("twitch", {}).get("channel")

    seen = already_labeled([args.dataset, ROOT / "eval" / "falsos_positivos.jsonl"])
    items = queue(read(logs), seen, args.muestra)
    if not items:
        print("nada nuevo que etiquetar")
        return
    keys = "  ".join(f"{i}={lab}" for i, lab in enumerate(labels))
    print(f"{len(items)} mensajes. Teclas: {keys}\n  Enter = la del bot · s = saltar · q = salir\n")

    added = reviewed_shadow = unfair = 0
    with args.dataset.open("a", encoding="utf-8") as out:
        for n, r in enumerate(items, 1):
            print(f"--- {n}/{len(items)} " + "-" * 50)
            for u, t in (r.get("contexto") or [])[-6:]:
                print(f"   [{u}] {t}")
            for t in r.get("previos") or []:
                print(f"   (antes, {r['login']}) {t}")
            if r.get("responde_a"):
                print(f"   responde a [{r['responde_a'][0]}]: {r['responde_a'][1]}")
            print(f">> [{r['login']}] {r['texto']}")
            bot_label = r["categoria"] if r["accion"] != "nada" else NINGUNA
            shadow = " (sombra)" if r.get("sombra") else ""
            print(f"   bot: {r['accion']}{shadow} · {r['categoria']} {r['conf']:.0%}")
            ans = input("   etiqueta: ").strip().lower()
            if ans == "q":
                break
            if ans == "s":
                continue
            if ans == "":
                label = bot_label
            elif ans.isdigit() and int(ans) < len(labels):
                label = labels[int(ans)]
            else:
                print("   tecla no válida, salto")
                continue
            out.write(json.dumps(to_example(r, label, channel), ensure_ascii=False) + "\n")
            added += 1
            if r["accion"] == "borrar" and r.get("sombra"):
                reviewed_shadow += 1
                unfair += policy.expected(label) == NINGUNA

    print(f"\n{added} ejemplos añadidos a {args.dataset}")
    if reviewed_shadow:
        print(f"borrados en sombra revisados: {reviewed_shadow}, injustos: {unfair}")
        if not unfair:
            print("ningún borrado injusto en estos registros")


if __name__ == "__main__":
    main()
