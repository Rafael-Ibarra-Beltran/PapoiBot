"""De un veredicto del modelo a una acción concreta."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum

from .classifier import Verdict
from .policy import Policy


class Kind(str, Enum):
    NONE = "nada"
    ALERT = "aviso"  # confianza media, autor exento o respuesta del modelo dudosa
    DELETE = "borrar"  # borrar + strike (+ timeout según el strike)


@dataclass
class Decision:
    kind: Kind
    verdict: Verdict
    strike: int = 0  # número de strike vigente tras la decisión (solo DELETE)
    timeout_s: int = 0
    delete_ids: list[str] = field(default_factory=list)
    reason: str = ""
    new_strike: bool = False  # False: el borrado cuenta para un incidente ya abierto (misma ráfaga)


def decide(
    verdict: Verdict,
    policy: Policy,
    *,
    message_id: str,
    fragment_ids: list[str],
    exempt: str = "",
    active_strikes: int,
    open_incident: bool = False,
) -> Decision:
    """exempt: motivo por el que al autor nunca se le borra (mod, VIP, lista de confianza); vacío si no lo es."""
    t = policy.umbrales
    conf = verdict.confidence
    if conf < t.avisar:
        return Decision(Kind.NONE, verdict)
    if conf < t.borrar:
        return Decision(Kind.ALERT, verdict, reason=f"{verdict.category} ({conf:.0%}), confianza media")
    if exempt:
        return Decision(Kind.ALERT, verdict, reason=f"{verdict.category} ({conf:.0%}), {exempt}")
    if verdict.label_mass < t.masa_minima:
        return Decision(Kind.ALERT, verdict,
                        reason=f"{verdict.category} ({conf:.0%}), respuesta del modelo fuera de formato")
    hours = policy.strikes.caducan_horas
    if open_incident:  # misma ráfaga: se borra, pero la escalada cuenta incidentes, no mensajes
        strike = max(1, active_strikes)
        return Decision(Kind.DELETE, verdict, strike=strike, delete_ids=[*fragment_ids, message_id],
                        reason=f"PapoiBot: {verdict.category}. Strike {strike} (misma ráfaga).")
    strike = active_strikes + 1
    return Decision(
        Kind.DELETE,
        verdict,
        strike=strike,
        timeout_s=policy.strikes.timeout_for(strike),
        delete_ids=[*fragment_ids, message_id],
        reason=f"PapoiBot: {verdict.category}. Strike {strike} (caduca en {hours:g} h).",
        new_strike=True,
    )


class HeldAction(str, Enum):
    ALLOW = "automod_aprobar"
    DENY = "automod_rechazar"
    MODS = "automod_mods"  # dudoso: lo decide un mod


def decide_held(verdict: Verdict, policy: Policy) -> HeldAction:
    """Mensaje retenido por AutoMod: rechazar lo claro, aprobar lo claramente inocente, el resto a los mods."""
    a = policy.automod
    if verdict.label_mass < policy.umbrales.masa_minima:
        return HeldAction.MODS
    if verdict.confidence >= a.rechazar:
        return HeldAction.DENY
    if 1 - verdict.confidence >= a.aprobar:
        return HeldAction.ALLOW
    return HeldAction.MODS
