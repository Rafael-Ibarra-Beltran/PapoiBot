"""Carga y valida policy.yaml, la política editable que define qué se modera."""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, Field, field_validator, model_validator

NINGUNA = "ninguna"
_LABEL = re.compile(r"^[a-zñ]+$")


class Category(BaseModel):
    activa: bool = True
    descripcion: str
    ejemplos: list[str] = Field(default_factory=list)


class Thresholds(BaseModel):
    borrar: float = 0.85
    avisar: float = 0.50
    # Probabilidad mínima que el modelo pone en etiquetas válidas. Por debajo, la respuesta salió
    # fuera de formato y la confianza no es fiable: se avisa en vez de borrar.
    masa_minima: float = 0.5

    @model_validator(mode="after")
    def _order(self) -> "Thresholds":
        if not 0 < self.avisar < self.borrar <= 1:
            raise ValueError("se requiere 0 < avisar < borrar <= 1")
        if not 0 <= self.masa_minima < 1:
            raise ValueError("masa_minima entre 0 y 1")
        return self


class AutoModThresholds(BaseModel):
    """Mensajes que AutoMod retiene: PapoiBot los rechaza o aprueba solo cuando lo tiene claro."""
    rechazar: float = 0.85  # confianza de infracción mínima para rechazar
    aprobar: float = 0.90  # confianza mínima de que NO es infracción para aprobar

    @model_validator(mode="after")
    def _range(self) -> "AutoModThresholds":
        if not (0 < self.rechazar <= 1 and 0 < self.aprobar <= 1):
            raise ValueError("umbrales de automod entre 0 y 1")
        if 1 - self.aprobar >= self.rechazar:
            raise ValueError("automod: aprobar y rechazar se solapan")
        return self


class Strikes(BaseModel):
    caducan_horas: float = 24
    # Índice = número de strike - 1. 0 significa "solo borrar". El último valor se repite.
    timeouts_segundos: list[int] = Field(default_factory=lambda: [0, 60, 600, 3600])

    @field_validator("timeouts_segundos")
    @classmethod
    def _non_empty(cls, v: list[int]) -> list[int]:
        if not v or any(s < 0 or s > 1_209_600 for s in v):
            raise ValueError("timeouts entre 0 y 1209600 s (límite de Twitch), al menos uno")
        return v

    def timeout_for(self, strike_number: int) -> int:
        return self.timeouts_segundos[min(strike_number, len(self.timeouts_segundos)) - 1]


class Policy(BaseModel):
    umbrales: Thresholds = Field(default_factory=Thresholds)
    strikes: Strikes = Field(default_factory=Strikes)
    automod: AutoModThresholds = Field(default_factory=AutoModThresholds)
    permitido: list[str] = Field(default_factory=list)
    falsos_amigos: list[str] = Field(default_factory=list)
    categorias: dict[str, Category]
    # Etiquetas inocentes explícitas: le dan al modelo un sitio donde poner lo que
    # "suena" mal pero no se borra (crítica, violencia del juego...). Un modelo
    # pequeño sin estas opciones tiende a meterlo todo en "insulto".
    sin_infraccion: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _labels(self) -> "Policy":
        all_labels = [*self.categorias, *self.sin_infraccion]
        for label in all_labels:
            if not _LABEL.match(label):
                raise ValueError(f"etiqueta inválida {label!r}: una palabra en minúsculas, sin acentos")
            if label == NINGUNA:
                raise ValueError(f"{NINGUNA!r} es reservada")
        if len(set(all_labels)) != len(all_labels):
            raise ValueError("una etiqueta está a la vez en categorias y sin_infraccion")
        if not self.active:
            raise ValueError("debe haber al menos una categoría activa")
        return self

    @property
    def active(self) -> dict[str, Category]:
        """Categorías que se moderan (infracciones)."""
        return {k: c for k, c in self.categorias.items() if c.activa}

    @property
    def benign(self) -> dict[str, str]:
        """Etiquetas que no se borran, con su descripción: sin_infraccion + categorías inactivas."""
        inactive = {k: c.descripcion for k, c in self.categorias.items() if not c.activa}
        return {**self.sin_infraccion, **inactive}

    @property
    def labels(self) -> list[str]:
        """Todas las etiquetas que el modelo puede responder."""
        return [*self.active, *self.benign, NINGUNA]

    def expected(self, category: str) -> str:
        """Etiqueta esperada para una categoría: las inactivas cuentan como 'ninguna'."""
        c = self.categorias.get(category)
        return category if c and c.activa else NINGUNA


def load_policy(path: str | Path) -> Policy:
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return Policy.model_validate(data)
