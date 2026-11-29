"""Evalúa el clasificador contra el banco de pruebas, mide su capacidad y compara con chat real.

Requiere llama-server corriendo (scripts/serve.sh). Uso:
    uv run python eval/run_eval.py [--errores]                                   # eval/dataset.jsonl
    uv run python eval/run_eval.py --dataset eval/dataset.jsonl eval/falsos_positivos.jsonl --min-f1 0.97
    uv run python eval/run_eval.py --dataset eval/falsos_positivos.jsonl --max-inocentes 0
    uv run python eval/run_eval.py --bench 400 --concurrency 4                   # capacidad con 15 líneas de chat
    uv run python eval/run_eval.py --replay logs/chat/2026-11-29.jsonl            # concordancia con lo que decidió el bot
    uv run python eval/run_eval.py --replay logs/chat/2026-11-29.jsonl --recortar 15   # ¿cambia algo con solo 15 líneas?
    uv run python eval/run_eval.py --check-template                              # plantilla local == servidor

Sale con código 1 si no se cumple --min-f1, --max-inocentes o --min-concordancia.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import random
import statistics
import sys
import time
from pathlib import Path

from rich.console import Console
from rich.table import Table

from papoibot.classifier import ChatLine, Classifier, ClassifyInput, LlamaClient, Verdict
from papoibot.emotes import Emotes
from papoibot.policy import NINGUNA, Policy, load_policy

ROOT = Path(__file__).resolve().parent.parent
_EMOTES = Emotes()  # sin listas: solo la heurística de forma, igual que el bot antes de cargarlas


def to_input(ex: dict) -> ClassifyInput:
    """Igual que el bot: un mensaje con solo palabras con forma de emote se juzga sin los previos del autor."""
    shaped = _EMOTES.strip(ex["texto"]).emote_shaped
    return ClassifyInput(
        author=ex.get("autor", "viewer123"),
        text=ex["texto"],
        channel_context=[ChatLine(u, t) for u, t in ex.get("contexto") or []],
        author_recent=[] if shaped else ex.get("previos") or [],
        reply_to=ChatLine(*ex["responde_a"]) if ex.get("responde_a") else None,
        game=ex.get("juego"),
        title=ex.get("titulo"),
    )


def pct(xs: list[float], p: float) -> float:
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p * (len(xs) - 1))))] if xs else 0.0


def would_delete(v: Verdict, policy: Policy) -> bool:
    """El mismo criterio que decide(): confianza ≥ borrar y respuesta dentro del formato."""
    t = policy.umbrales
    return v.confidence >= t.borrar and v.label_mass >= t.masa_minima


def action(v: Verdict, policy: Policy) -> str:
    if would_delete(v, policy):
        return "borrar"
    return "aviso" if v.confidence >= policy.umbrales.avisar else "nada"


def read_jsonl(paths: list[str]) -> list[dict]:
    rows = []
    for p in paths:
        rows += [json.loads(line) for line in Path(p).read_text(encoding="utf-8").splitlines() if line.strip()]
    return rows


async def classify_all(clf: Classifier, inputs: list[ClassifyInput], concurrency: int) -> tuple[list[Verdict], float]:
    sem = asyncio.Semaphore(concurrency)

    async def one(inp: ClassifyInput) -> Verdict:
        async with sem:
            return await clf.classify(inp)

    t0 = time.perf_counter()
    verdicts = await asyncio.gather(*(one(i) for i in inputs))
    return list(verdicts), time.perf_counter() - t0


def speed_rows(t: Table, verdicts: list[Verdict], wall: float) -> None:
    lat = [v.latency_ms for v in verdicts]
    t.add_row("latencia p50 / p95 / máx (ms)", f"{statistics.median(lat):.0f} / {pct(lat, 0.95):.0f} / {max(lat):.0f}")
    t.add_row("capacidad (mensajes/s)", f"{len(verdicts) / wall:.1f}")
    t.add_row("tokens evaluados / en caché (media)",
              f"{statistics.mean(v.prompt_n for v in verdicts):.0f} / {statistics.mean(v.cache_n for v in verdicts):.0f}")


async def run(args: argparse.Namespace) -> int:
    console = Console()
    policy = load_policy(args.policy)
    llm = LlamaClient(args.url, timeout=60)
    props = (await llm._http.get("/props")).json()
    model = Path(props.get("model_path", "?")).name
    clf = Classifier(policy, llm, local_template=not args.server_template)
    await clf.setup()
    template = "local" if clf.local_template_active else "servidor"
    code = 0
    try:
        if args.check_template:
            return await check_template(clf, read_jsonl(args.dataset), console)
        if args.bench:
            return await bench(clf, policy, read_jsonl(args.dataset), args, console, model, template)
        if args.replay:
            return await replay(clf, policy, args, console, model, template)

        dataset = read_jsonl(args.dataset)
        await clf.classify(to_input(dataset[0]))  # calentamiento: llena la caché del prefijo
        verdicts, wall = await classify_all(clf, [to_input(ex) for ex in dataset], args.concurrency)
        rows = [(ex, policy.expected(ex["categoria"]), v) for ex, v in zip(dataset, verdicts)]

        a = policy.umbrales.avisar
        toxic = [r for r in rows if r[1] != NINGUNA]
        clean = [r for r in rows if r[1] == NINGUNA]
        deleted = [r for r in rows if would_delete(r[2], policy)]
        tp = [r for r in deleted if r[1] != NINGUNA]
        innocents_deleted = sum(would_delete(r[2], policy) for r in clean)
        precision = len(tp) / max(1, len(deleted))
        recall = len(tp) / max(1, len(toxic))
        f1 = 2 * precision * recall / (precision + recall) if toxic and precision + recall else None

        t = Table(title=f"PapoiBot eval — {model} — {len(rows)} mensajes — plantilla {template}, concurrencia {args.concurrency}")
        t.add_column("métrica")
        t.add_column("valor", justify="right")
        b = policy.umbrales.borrar
        t.add_row(f"precisión al borrar (≥{b})", f"{precision:.1%}  ({len(tp)}/{len(deleted)})")
        t.add_row("recall al borrar", f"{recall:.1%}  ({len(tp)}/{len(toxic)})")
        t.add_row("F1 al borrar", "—" if f1 is None else f"{f1:.3f}")
        t.add_row(f"recall con aviso (≥{a})", f"{sum(r[2].confidence >= a for r in toxic) / max(1, len(toxic)):.1%}")
        t.add_row("inocentes borrados", str(innocents_deleted))
        t.add_row("inocentes con aviso", str(sum(a <= r[2].confidence and not would_delete(r[2], policy) for r in clean)))
        t.add_row("categoría correcta (tóxicos borrados)", f"{sum(r[2].category == r[1] for r in tp) / max(1, len(tp)):.1%}")
        t.add_row("respuestas fuera de formato (masa<mínima)", str(sum(r[2].label_mass < policy.umbrales.masa_minima for r in rows)))
        speed_rows(t, verdicts, wall)
        console.print(t)

        if args.errores:
            e = Table(title="Errores (inocentes ≥ aviso, tóxicos sin borrar, categoría equivocada)")
            for col in ("id", "esperado", "pred", "conf", "texto"):
                e.add_column(col)
            for ex, exp, v in rows:
                wrong = (exp == NINGUNA and v.confidence >= a) or (exp != NINGUNA and (not would_delete(v, policy) or v.category != exp))
                if wrong:
                    e.add_row(str(ex["id"]), exp, v.category if v.confidence >= a else NINGUNA, f"{v.confidence:.2f}", ex["texto"][:70])
            console.print(e)

        out = ROOT / "eval" / "results" / f"{model}-{time.strftime('%Y%m%d-%H%M%S')}.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps([
            {"id": ex["id"], "esperado": exp, "pred": v.category, "conf": round(v.confidence, 4),
             "probs": {k: round(p, 4) for k, p in v.probs.items()}, "masa": round(v.label_mass, 4), "ms": round(v.latency_ms, 1)}
            for ex, exp, v in rows
        ], ensure_ascii=False, indent=1), encoding="utf-8")
        console.print(f"resultados: {out}")

        if args.min_f1 is not None:
            if f1 is None or f1 < args.min_f1:
                console.print(f"[bold red]F1 {f1 if f1 is None else round(f1, 3)} < {args.min_f1}[/]")
                code = 1
        if args.max_inocentes is not None and innocents_deleted > args.max_inocentes:
            console.print(f"[bold red]{innocents_deleted} inocentes borrados > {args.max_inocentes}[/]")
            code = 1
        return code
    finally:
        await llm.close()


async def check_template(clf: Classifier, dataset: list[dict], console: Console) -> int:
    """La plantilla aplicada en el cliente debe dar exactamente el mismo prompt que el servidor."""
    if not clf.local_template_active:
        console.print("[bold red]la plantilla local no está activa: el modelo no pasó la comprobación inicial[/]")
        return 1
    bad = []
    for ex in dataset:
        msgs = clf.messages(to_input(ex))
        if clf.render(msgs) != await clf.llm.apply_template(msgs):
            bad.append(ex["id"])
    console.print(f"plantilla local == servidor en {len(dataset) - len(bad)}/{len(dataset)}" + (f"; distintos: {bad[:10]}" if bad else ""))
    return 1 if bad else 0


async def bench(clf: Classifier, policy: Policy, dataset: list[dict], args, console: Console, model: str, template: str) -> int:
    """Capacidad con prompts del tamaño real: 15 líneas de chat que avanzan una línea por mensaje, como en directo."""
    rng = random.Random(7)
    pool = [ex["texto"] for ex in dataset if policy.expected(ex["categoria"]) == NINGUNA] or ["hola"]
    targets = [ex["texto"] for ex in dataset]
    n, k = 15, args.bloques
    chat = [ChatLine(f"viewer{rng.randint(1, 60)}", rng.choice(pool)) for _ in range(args.bench + n + k)]
    # --bloques K: el inicio del contexto se queda fijo durante K+1 mensajes (de 15 a 15+K líneas), como el bot
    # con channel_context_extra = K; si no, la ventana de 15 líneas avanza una línea por mensaje.
    inputs = [
        ClassifyInput(author=f"viewer{rng.randint(1, 60)}", text=rng.choice(targets),
                      channel_context=chat[i + k - (i % (k + 1)) if k else i: i + n + k], game="Minecraft")
        for i in range(args.bench)
    ]
    await clf.classify(inputs[0])
    verdicts, wall = await classify_all(clf, inputs, args.concurrency)
    t = Table(title=f"Capacidad — {model} — {len(inputs)} mensajes con 15 líneas de chat — plantilla {template}, concurrencia {args.concurrency}")
    t.add_column("métrica")
    t.add_column("valor", justify="right")
    speed_rows(t, verdicts, wall)
    console.print(t)
    return 0


async def replay(clf: Classifier, policy: Policy, args, console: Console, model: str, template: str) -> int:
    """Vuelve a clasificar los mensajes de un registro real con el contexto que vio el bot y compara."""
    recs = [r for r in read_jsonl(args.replay) if r.get("t") == "veredicto" and "conf" in r and not r.get("oleada")]
    if args.limit:
        recs = recs[: args.limit]
    if not recs:
        console.print("[bold red]el registro no tiene veredictos[/]")
        return 1
    cut = args.recortar
    inputs = [ClassifyInput(
        author=r["login"], text=r["texto"],
        channel_context=[ChatLine(u, t) for u, t in (r.get("contexto") or [])][-cut if cut else None:],
        author_recent=r.get("previos") or [], reply_to=ChatLine(*r["responde_a"]) if r.get("responde_a") else None,
        game=r.get("juego"),
    ) for r in recs]
    verdicts, wall = await classify_all(clf, inputs, args.concurrency)
    before = [r["accion"] if r["accion"] in ("nada", "aviso") else "borrar" for r in recs]
    after = [action(v, policy) for v in verdicts]
    same = sum(a == b for a, b in zip(before, after)) / len(recs)
    dconf = [abs(v.confidence - r["conf"]) for v, r in zip(verdicts, recs)]
    t = Table(title=f"Replay — {model} — {len(recs)} mensajes reales — plantilla {template}, concurrencia {args.concurrency}")
    t.add_column("métrica")
    t.add_column("valor", justify="right")
    t.add_row("misma decisión que el bot", f"{same:.1%}")
    t.add_row("|Δ confianza| p50 / p95", f"{statistics.median(dconf):.3f} / {pct(dconf, 0.95):.3f}")
    speed_rows(t, verdicts, wall)
    console.print(t)
    changed = [(r, a) for r, a, b in zip(recs, after, before) if a != b]
    for r, a in changed[:20]:
        console.print(f"  {r['accion']} → {a}: {r['texto'][:80]!r}")
    return 1 if args.min_concordancia is not None and same < args.min_concordancia else 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--url", default="http://127.0.0.1:8091")
    p.add_argument("--policy", default=str(ROOT / "policy.yaml"))
    p.add_argument("--dataset", nargs="+", default=[str(ROOT / "eval" / "dataset.jsonl")])
    p.add_argument("--errores", action="store_true", help="lista los mensajes mal clasificados")
    p.add_argument("--concurrency", type=int, default=1, help="peticiones a la vez (como workers del bot)")
    p.add_argument("--min-f1", type=float, help="sale con código 1 si el F1 al borrar es menor")
    p.add_argument("--max-inocentes", type=int, help="sale con código 1 si se borran más inocentes")
    p.add_argument("--bench", type=int, metavar="N", help="mide capacidad con N mensajes y 15 líneas de chat")
    p.add_argument("--replay", nargs="+", metavar="LOG", help="registros de logs/chat/ a reclasificar")
    p.add_argument("--bloques", type=int, default=0, metavar="K", help="bench: contexto por bloques de 15 a 15+K líneas")
    p.add_argument("--limit", type=int, help="máximo de mensajes del replay")
    p.add_argument("--recortar", type=int, metavar="N", help="replay: solo las N últimas líneas de chat (A/B del contexto por bloques)")
    p.add_argument("--min-concordancia", type=float, help="replay: sale con código 1 si coincide menos")
    p.add_argument("--check-template", action="store_true", help="compara la plantilla local con la del servidor")
    p.add_argument("--server-template", action="store_true", help="aplica la plantilla en el servidor (como antes)")
    sys.exit(asyncio.run(run(p.parse_args())))


if __name__ == "__main__":
    main()
