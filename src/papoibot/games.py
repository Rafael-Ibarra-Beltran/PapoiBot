"""Qué juego está abierto en este PC: procesos de Steam/Proton y juegos nativos de una tabla.

Todo es puro salvo scan_processes() y steam_apps(), que leen /proc y las bibliotecas de Steam.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path

STEAM_ROOT = Path.home() / ".local/share/Steam"

# Apps de Steam que no son juegos: aparecen en los procesos de cualquier juego con Proton o runtime.
TOOL_NAME = re.compile(r"^(Proton\b|Steam Linux Runtime|Steamworks Common Redistributables|SteamVR|Steam Controller Configs)", re.I)


@dataclass(frozen=True)
class Proc:
    pid: int
    exe: str
    cmdline: tuple[str, ...]
    start: int  # starttime de /proc/<pid>/stat (ticks desde el arranque del PC)

    @property
    def haystack(self) -> str:
        """exe + cmdline en minúsculas y con / (Proton pasa rutas de Windows: Z:\\storage\\...)."""
        return " ".join((self.exe, *self.cmdline)).replace("\\", "/").lower()


@dataclass(frozen=True)
class SteamApp:
    appid: str
    name: str
    installdir: str


@dataclass(frozen=True)
class Detected:
    key: str  # "steam:3527290" o "juego:minecraft": identifica el juego aunque cambien sus procesos
    query: str  # nombre de la categoría a buscar en Twitch
    start: int


def _start_ticks(stat: str) -> int:
    # El campo 2 (comm) va entre paréntesis y puede tener espacios: se cuenta desde el último ")".
    return int(stat.rsplit(")", 1)[1].split()[19])


def scan_processes(proc: Path = Path("/proc")) -> list[Proc]:
    out = []
    for d in proc.iterdir():
        if not d.name.isdigit():
            continue
        try:
            raw = (d / "cmdline").read_bytes()
            if not raw:
                continue  # hilos del kernel y zombis
            try:
                exe = os.readlink(d / "exe")
            except OSError:
                exe = ""
            start = _start_ticks((d / "stat").read_text())
        except (OSError, ValueError, IndexError):  # el proceso terminó a mitad de la lectura o no es nuestro
            continue
        cmd = tuple(a for a in raw.decode(errors="replace").split("\0") if a)
        out.append(Proc(int(d.name), exe, cmd, start))
    return out


def _vdf(text: str, key: str) -> list[str]:
    return re.findall(rf'"{key}"\s+"((?:[^"\\]|\\.)*)"', text, re.I)


def steam_apps(root: Path = STEAM_ROOT) -> dict[str, SteamApp]:
    """Juegos instalados en todas las bibliotecas de Steam (libraryfolders.vdf), sin las herramientas."""
    libs = [root]
    try:
        libs += [Path(p) for p in _vdf((root / "steamapps/libraryfolders.vdf").read_text(errors="replace"), "path")]
    except OSError:
        pass
    apps: dict[str, SteamApp] = {}
    for lib in dict.fromkeys(libs):
        for f in (lib / "steamapps").glob("appmanifest_*.acf"):
            try:
                text = f.read_text(errors="replace")
            except OSError:
                continue
            appid, name, installdir = (_vdf(text, k) for k in ("appid", "name", "installdir"))
            if appid and name and installdir and not TOOL_NAME.match(name[0]):
                apps[appid[0]] = SteamApp(appid[0], name[0].replace('\\"', '"'), installdir[0])
    return apps


TRADEMARKS = re.compile("[™®©]")
_REAPER_APPID = re.compile(r"^AppId=(\d+)$")


def _steam_appid(p: Proc, by_dir: dict[str, str]) -> str | None:
    # El "reaper" de Steam envuelve cada juego que lanza y lleva su AppId en la línea de comandos.
    if p.cmdline and p.cmdline[0].endswith("reaper"):
        for a in p.cmdline:
            if m := _REAPER_APPID.match(a):
                return m.group(1)
    hay = p.haystack
    for d, appid in by_dir.items():
        if d in hay:
            return appid
    return None


def detect(procs: list[Proc], apps: dict[str, SteamApp], juegos: dict[str, str],
           renombrar: dict[str, str], ignorar: list[str], own_pid: int = -1) -> Detected | None:
    """El juego abierto más reciente, o None.

    Un juego empieza con su proceso más antiguo: Proton lanza hijos todo el rato y, si contara el más
    nuevo, dos juegos abiertos a la vez se turnarían.
    """
    ignore_ids = {i for i in ignorar if i.isdigit()}
    ignore_txt = [i.lower() for i in ignorar if not i.isdigit()]
    by_dir = {f"steamapps/common/{a.installdir.lower()}/": a.appid for a in apps.values() if a.appid not in ignore_ids}
    native = {k.lower(): v for k, v in juegos.items()}
    rename = {k.lower(): v for k, v in renombrar.items()}
    found: dict[str, Detected] = {}
    for p in procs:
        if p.pid == own_pid:
            continue
        hay = p.haystack
        if any(t in hay for t in ignore_txt):
            continue
        det = None
        if (appid := _steam_appid(p, by_dir)) and appid in apps and appid not in ignore_ids:
            name = apps[appid].name
            clean = " ".join(TRADEMARKS.sub("", name).split())  # Twitch no los usa
            det = Detected(f"steam:{appid}", rename.get(name.lower()) or rename.get(clean.lower()) or clean, p.start)
        else:
            for key, cat in native.items():
                if key in hay:
                    det = Detected(f"juego:{key}", cat, p.start)
                    break
        if det and (det.key not in found or p.start < found[det.key].start):
            found[det.key] = det
    return max(found.values(), key=lambda d: (d.start, d.key), default=None)
