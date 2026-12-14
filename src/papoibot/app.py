"""El bot: chat → contexto → cola → modelo → decisión → acción."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import asdict, replace
from pathlib import Path

import httpx

from . import replies, titles
from .alerts import Alerts
from .anon import anonymize_example
from .category import HOLD, AutoCategory, Category
from .chatcmds import (
    BUILTINS,
    MODS_ONLY,
    VALID_NAME,
    CommandFile,
    Cooldowns,
    TextCommand,
    cmd_name,
    hace,
    load_commands,
    render,
    repeats_user_text,
)
from .chatlog import ChatLog
from .classifier import (
    ChatLine,
    Classifier,
    ClassifyInput,
    GenerationTruncated,
    LlamaClient,
    Verdict,
    fragment_count,
)
from .commands import HELP, parse_command
from .config import Config
from .context import ChatContext, ChatMsg, Snapshot
from .decide import Decision, HeldAction, Kind, decide, decide_held
from .emotes import Emotes
from .events import ChatEvent, Thanks
from .games import Detected, detect, scan_processes, steam_apps
from .metrics import Metrics
from .normalize import normalize
from .obs import ObsScene
from .policy import NINGUNA, load_policy
from .songs import SONG_CMDS, SongRequests, is_song_link
from .spotify import Spotify
from .store import FlagRow, Store
from .twitch_io import TwitchIO
from .vip import VipTracker
from .waves import Waves

log = logging.getLogger(__name__)


NOTICE_USER_COOLDOWN_S = 60  # como mucho un aviso de borrado por usuario cada minuto
NOTICE_MAX, NOTICE_WINDOW_S = 5, 30  # y 5 avisos en total cada 30 s: una raid no provoca otra ola de mensajes
HELIX_CONCURRENCY = 10  # acciones simultáneas sobre Twitch como mucho (una oleada no satura la API)
EMOTES_REFRESH_S = 1800
HELD_MAX_AGE_S = 60  # un mensaje retenido no se ve todavía: puede esperar más que uno del chat
ALLOWED_MEMORY_S = 120  # un mensaje que PapoiBot aprobó en AutoMod vuelve al chat: no se revisa otra vez
CATEGORY_POLL_S = 60  # lectura de la categoría y de si hay directo (los cambios a mano llegan antes por EventSub)
CATEGORY_MISS_RETRY_S = 600  # una categoría que Twitch no encontró se vuelve a buscar pasado este tiempo
TITLE_PROPOSAL_S = 300  # una propuesta de título se puede aplicar con "ok" durante este tiempo
TITLE_EXAMPLES = 8  # títulos recientes del canal que ve el modelo al generar uno
TITLE_HISTORY = 20  # títulos que se guardan (y directos pasados con los que se llena la primera vez)
REPLY_WAIT_S = 2  # una respuesta espera como mucho esto a que la moderación no tenga cola; si no, no se da


def _duration(s: int) -> str:
    return f"{s // 3600} h" if s >= 3600 and s % 3600 == 0 else f"{s // 60} min" if s >= 60 and s % 60 == 0 else f"{s} s"


def _ms(seconds: float) -> float:
    return round(seconds * 1000, 1)


class App:
    def __init__(self, cfg: Config, base_dir: Path, *, twitch=None, llm=None, alerts=None, emotes=None,
                 spotify=None, clock: Callable[[], float] = time.time):
        b = cfg.bot
        self.cfg = cfg
        self.base = base_dir
        self.clock = clock  # hora de pared para strikes y registro; inyectable en los tests
        self.policy_path = base_dir / b.policy
        self.policy = load_policy(self.policy_path)
        self.alerts = alerts or Alerts(b.discord_webhook)
        self.store = Store(base_dir / b.db)
        self.trusted = self.store.trusted_ids()
        self.chatlog = ChatLog(base_dir / b.chat_log_dir, b.retention_days, clock=clock)
        self.llm = llm or LlamaClient(cfg.llm.url, timeout=cfg.llm.timeout_s)
        self.classifier = Classifier(self.policy, self.llm)
        self.ctx = ChatContext(b.channel_context, b.author_context, b.author_window_s, b.channel_context_extra)
        self.emotes = emotes or Emotes()
        self.waves = Waves(b.author_window_s)
        self.twitch = twitch or TwitchIO(cfg.twitch, base_dir)
        self.queue: asyncio.Queue[ChatMsg] = asyncio.Queue()
        self.shadow = b.shadow
        self.game = ""
        self.title = ""
        self.started = time.time()
        self.metrics = Metrics()
        self.counts: Counter[str] = Counter()
        self.llm_down = False
        self._last_backlog_alert = 0.0
        self._last_reject_alert = 0.0
        self._busy: dict[str, deque[ChatMsg]] = {}  # autor → mensajes suyos que esperan a que termine el actual
        self._pending = 0
        self._idle = asyncio.Event()
        self._idle.set()
        self._helix = asyncio.Semaphore(HELIX_CONCURRENCY)
        self._chat_tasks: set[asyncio.Task] = set()
        self._bg_tasks: set[asyncio.Task] = set()
        self._notice_by_user: dict[str, float] = {}
        self._notice_times: deque[float] = deque()
        self._allowed: dict[str, float] = {}  # id o (usuario, texto) aprobado en AutoMod → cuándo
        # categoría automática
        self.auto: AutoCategory | None = None
        self.obs: ObsScene | None = None
        self.live = False
        self.detected: Detected | None = None
        self._cat_wake = asyncio.Event()
        self._cat_cache: dict[str, Category] = {}
        self._cat_miss: dict[str, float] = {}
        self._cat_shown: Category | None = None  # último aviso de error, para no repetirlo
        # token de la cuenta del canal: categoría y título
        self.channel_ready = False
        self.channel_error = "falta autorizar la cuenta del canal: ejecuta 'papoibot auth-canal'"
        self._title_proposal: tuple[str, float] | None = None  # (título, cuándo) a la espera de "ok"
        # comandos públicos y agradecimientos
        self.cmd_path = base_dir / cfg.comandos.archivo
        self.cmds = CommandFile()
        if err := self.load_cmd_file():
            self.alerts.send("error", f"{cfg.comandos.archivo} tiene un error, arranco sin sus comandos: {err}")
        self.custom = self.store.custom_commands()  # !papoi cmd: nombre → respuesta
        self._cmd_waiting: dict[str, ChatMsg] = {}  # id → comando de un espectador a la espera de su veredicto
        self.cooldowns = Cooldowns()
        self._reply_waiting: dict[str, ChatMsg] = {}  # id → mención al bot a la espera de su veredicto
        self._replied: dict[str, float] = {}  # user_id ("" = todo el chat) → última respuesta (monotonic)
        self.thanks = Thanks(cfg.eventos, store=self.store, say=self._announce, is_live=lambda: self.live,
                             alert=lambda text: self.alerts.send("aviso", text, discord=True),
                             shoutout=self._shoutout, spawn=self._spawn)
        # peticiones de canciones
        self.songs: SongRequests | None = None
        if cfg.spotify.enabled:
            sp = spotify or Spotify(cfg.spotify.client_id, base_dir / cfg.spotify.token_file)
            self.songs = SongRequests(cfg.spotify, sp, say=self._chat, is_live=lambda: self.live,
                                      alert=lambda level, text: self.alerts.send(level, text, discord=True))
        # VIP automático por asistencia
        self.vip = VipTracker(cfg.vip, store=self.store, api=self.twitch, say=self._announce, clock=clock,
                              alert=lambda level, text: self.alerts.send(level, text, discord=True),
                              blocked=self.thanks.blocked)

    # ---------- ciclo de vida ----------

    async def run(self) -> None:
        if not await self.llm.health():
            raise SystemExit(f"llama-server no responde en {self.cfg.llm.url}. Arráncalo con scripts/serve.sh")
        await self.classifier.setup()
        await self._check_speed()
        self.store.purge(self.cfg.bot.retention_days)
        self.chatlog.purge()
        await self.twitch.connect(self.on_message)
        self.alerts.send(
            "info",
            f"conectado a #{self.cfg.twitch.channel} como {self.twitch.bot_login}. "
            f"Modo sombra: {'sí (no borra nada)' if self.shadow else 'no (borra de verdad)'}",
            discord=True,
        )
        if self.cfg.bot.automod:
            try:
                await self.twitch.listen_automod(self.on_held)
            except Exception as e:  # sin AutoMod el resto sigue funcionando
                self.alerts.send("error", f"no pude suscribirme a los mensajes retenidos por AutoMod: {e!r}")
        await self._connect_channel()
        if self.songs and not self.songs.spotify.authorized():
            self.alerts.send("error", "falta autorizar Spotify: ejecuta 'papoibot auth-spotify' (!sr no funcionará)")
        if self.cfg.eventos.enabled:  # cada suscripción por separado: si una falla, la otra sigue
            subscriptions = (("subs, regalos y raids", lambda: self.twitch.listen_notifications(self.on_chat_event)),
                             ("follows", lambda: self.twitch.listen_follows(self.on_follow)))
            for what, subscribe in subscriptions:
                try:
                    await subscribe()
                except Exception as e:  # sin agradecimientos el resto sigue funcionando
                    self.alerts.send("error", f"no pude suscribirme a {what}: {e!r}")
        self._chat("PapoiBot activo")
        tasks = [asyncio.create_task(self.worker()) for _ in range(self.cfg.bot.workers)]
        tasks += [asyncio.create_task(self._poll_channel_info()), asyncio.create_task(self._purge_hourly()),
                  asyncio.create_task(self._refresh_emotes())]
        if self.cfg.categoria.enabled:
            tasks.append(asyncio.create_task(self._auto_category()))
        try:
            await asyncio.Event().wait()  # hasta Ctrl+C
        finally:
            for t in [*tasks, *self._bg_tasks]:
                t.cancel()
            await asyncio.gather(*tasks, *self._bg_tasks, return_exceptions=True)
            await self.flush_chat()
            await self.twitch.close()
            await self.llm.close()
            await self.alerts.close()
            if self.songs:
                await self.songs.close()
            self.chatlog.close()
            self.store.close()

    async def _check_speed(self) -> None:
        """Mide una clasificación con contexto lleno; si es lenta, probablemente el modelo está en CPU.

        La segunda prueba usa otro chat: solo la política queda en caché, como con un mensaje real.
        """
        n = self.cfg.bot.channel_context

        def probe(text: str) -> ClassifyInput:
            lines = [ChatLine(f"viewer{i}", f"{text} {i}") for i in range(n)]
            return ClassifyInput(author="prueba", text="hola a todos", channel_context=lines)

        await self.classifier.classify(probe("qué modpack es este?"))  # llena la caché del prefijo
        ms = (await self.classifier.classify(probe("alguien sabe la seed del mundo?"))).latency_ms
        level = "error" if ms > 400 else "info"
        hint = ": ¿está el modelo en la GPU? Revisa logs/llama-server.log" if ms > 400 else ""
        self.alerts.send(level, f"latencia del modelo con contexto lleno: {ms:.0f} ms{hint}")

    async def _connect_channel(self) -> None:
        """Token de la cuenta del canal (papoibot auth-canal), para cambiar la categoría y el título y dar VIP."""
        path = self.base / self.cfg.categoria.token_file
        v = self.cfg.vip
        if path.exists():
            try:
                await self.twitch.connect_channel(path, vips=v.enabled)
                self.channel_ready = True
                self.vip.ready = self.twitch.vip_ready
            except Exception as e:  # sin él, el bot modera igual
                self.channel_error = str(e)
                self.alerts.send("error", f"no pude cargar el token de la cuenta del canal: {e}")
        if v.enabled:
            if v.modo == "auto" and not self.vip.ready:
                self.alerts.send("error", "VIP automático en modo prueba: falta el permiso de VIP en la cuenta del "
                                          "canal. Ejecuta 'papoibot auth-canal' y reinicia el bot")
            else:
                self.alerts.send("info", f"VIP automático activo ({'de verdad' if self.vip.real else 'en prueba'})")

    async def _poll_channel_info(self) -> None:
        await self._seed_titles()
        while True:
            try:
                game, title = await self.twitch.channel_info()
                if title and title != self.title:
                    self.store.add_title(title, now=self.clock(), keep=TITLE_HISTORY)
                self.game, self.title = game, title
                stream = await self.twitch.stream()
                self.live = stream is not None  # agradecimientos solo en directo
            except Exception as e:  # no crítico: el contexto de juego es una ayuda
                log.warning("no se pudo leer la info del canal: %s", e)
            else:  # solo con una respuesta de Twitch: un error al preguntar no es un directo terminado
                try:
                    await self.vip.tick(stream)
                except Exception as e:
                    log.warning("VIP automático: %r", e)
            await asyncio.sleep(60)

    async def _seed_titles(self) -> None:
        """La primera vez, el historial de títulos se llena con los de los directos pasados."""
        if self.store.recent_titles(1):
            return
        try:
            past = await self.twitch.past_titles(TITLE_HISTORY)
        except Exception as e:
            log.warning("no se pudieron leer los títulos de los directos pasados: %r", e)
            return
        for title, ts in reversed(past):
            self.store.add_title(title, now=ts, keep=TITLE_HISTORY)

    # ---------- categoría automática ----------

    async def _auto_category(self) -> None:
        c = self.cfg.categoria
        try:
            if not self.channel_ready:
                raise RuntimeError(self.channel_error)
            default = await self.resolve_category(c.default)
            if default is None:
                raise RuntimeError(f"no existe la categoría {c.default!r} en Twitch")
        except Exception as e:
            self.alerts.send("error", f"categoría automática desactivada: {e}")
            return
        self.auto = AutoCategory(default, c.enter_s, c.exit_s)
        try:
            await self.twitch.listen_channel_update(self.on_channel_update)
        except Exception as e:  # sigue valiendo la lectura periódica, solo que más lenta
            log.warning("sin aviso inmediato de cambios de categoría (channel.update): %r", e)
        obs_task = None
        if c.escenas:
            self.obs = ObsScene(c.obs_url, c.obs_password, self._cat_wake.set, self.alerts.send)
            obs_task = asyncio.create_task(self.obs.run())
        self.alerts.send("info", "categoría automática activa")
        last_poll = -1e9
        try:
            while True:
                self._cat_wake.clear()
                try:
                    if time.monotonic() - last_poll >= CATEGORY_POLL_S:
                        last_poll = time.monotonic()
                        self._channel_seen(await self.twitch.channel_category(), event=False)
                        self.live = await self.twitch.is_live()
                    await self._category_tick()
                except Exception as e:  # Twitch caído un momento: se reintenta en la siguiente vuelta
                    log.warning("categoría automática: %r", e)
                try:
                    await asyncio.wait_for(self._cat_wake.wait(), c.poll_s)
                except TimeoutError:
                    pass
        finally:
            if obs_task:
                obs_task.cancel()
                await asyncio.gather(obs_task, return_exceptions=True)

    def _detect(self) -> Detected | None:
        c = self.cfg.categoria
        return detect(scan_processes(), steam_apps(), c.juegos, c.renombrar, c.ignorar, os.getpid())

    def _scene_query(self) -> str | None:
        scene = self.obs.scene if self.obs else None
        if scene is None:
            return None
        return {k.lower(): v for k, v in self.cfg.categoria.escenas.items()}.get(scene.lower())

    async def _category_tick(self) -> None:
        self.detected = det = await asyncio.to_thread(self._detect)
        game = None if det is None else (await self.resolve_category(det.query) or HOLD)
        scene = None
        if q := self._scene_query():
            scene = await self.resolve_category(q)
        if target := self.auto.observe(game, scene):
            await self._apply_category(target)

    async def resolve_category(self, query: str) -> Category | None:
        """Nombre → categoría de Twitch, con caché en memoria y en la base."""
        key = query.lower()
        if key in self._cat_cache:
            return self._cat_cache[key]
        if row := self.store.category(query):
            cat = Category(*row)
        else:
            if time.monotonic() - self._cat_miss.get(key, -1e9) < CATEGORY_MISS_RETRY_S:
                return None
            cat = await self.twitch.find_category(query)
            if cat is None:
                self._cat_miss[key] = time.monotonic()
                self.alerts.send("error", f"no encontré la categoría {query!r} en Twitch: corrígela en "
                                          "[categoria.renombrar] o [categoria.juegos]. No cambio la categoría")
                return None
            self.store.save_category(query, cat.id, cat.name)
            if cat.name.lower() != key:
                self.alerts.send("info", f"categoría: {query!r} → {cat.name!r} (búsqueda de Twitch). "
                                         "Si no es esa, corrígela en [categoria.renombrar]")
        self._cat_cache[key] = cat
        return cat

    async def _apply_category(self, target: Category) -> None:
        # El modo sombra no frena la categoría ni el título: solo afecta a la moderación.
        try:
            await self.twitch.set_category(target.id)
        except Exception as e:
            if target != self._cat_shown:
                self._cat_shown = target
                self.alerts.send("error", f"no pude cambiar la categoría a {target.name}: {e!r}")
            return
        self._cat_shown = None
        self.auto.applied(target)
        self.game = target.name
        self.alerts.send("info", f"categoría cambiada a {target.name}")
        if self.live and self.cfg.categoria.chat_template:
            self._chat(self.cfg.categoria.chat_template.format(categoria=target.name))

    async def on_channel_update(self, cat: Category) -> None:
        self._channel_seen(cat, event=True)

    def _channel_seen(self, cat: Category, *, event: bool) -> None:
        if self.auto and self.auto.twitch(cat, event=event):
            self.alerts.send("info", f"categoría cambiada a mano a {cat.name}: no la toco hasta que cambie lo "
                                     "detectado (!papoi categoria auto para volver)")

    async def category_command(self, args: list[str], say) -> None:
        if self.auto is None:
            say("la categoría automática no está activa")
            return
        if not args:
            det = self.detected
            scene = self.obs.scene if self.obs else None
            say(f"categoría {'fija a mano' if self.auto.locked else 'automática'} | juego: "
                f"{det.query if det else 'ninguno'} | escena OBS: {scene or 'sin OBS'} | "
                f"tocaría: {self.auto.target().name} | en Twitch: {self.auto.current.name if self.auto.current else '?'}")
            return
        if len(args) == 1 and args[0].lower() == "auto":
            self.auto.release()
            self._cat_wake.set()
            say("categoría automática otra vez")
            return
        query = " ".join(args)
        cat = await self.resolve_category(query)
        if cat is None:
            say(f"no encontré la categoría {query!r} en Twitch")
            return
        try:
            await self.twitch.set_category(cat.id)
        except Exception as e:
            say(f"no pude cambiar la categoría: {e!r}", chat="no pude cambiar la categoría")
            return
        self.auto.manual(cat)
        self.game = cat.name
        say(f"categoría: {cat.name}. Fija hasta que cambie el juego o la escena (!papoi categoria auto para volver)")

    # ---------- título ----------

    async def title_command(self, msg: ChatMsg, args: list[str], say, rest: str | None = None) -> None:
        # El título sale del texto tal cual (parse_command quita las @ y junta espacios).
        if rest is None:  # "!papoi titulo <texto>"; !title ya lo trae calculado
            parts = (msg.raw or msg.text).strip().split(None, 2)
            rest = parts[2].strip() if len(parts) == 3 else ""
        sub = args[0].lower() if args else ""
        if not args:
            pending = self._valid_proposal()
            say(f"título: {self.title or '(sin título)'}" + (f" | propuesta pendiente: {pending}" if pending else ""))
        elif sub == "generar":
            idea = rest.split(None, 1)[1] if len(rest.split(None, 1)) == 2 else ""
            try:
                title = await self.generate_title(idea)
            except Exception as e:
                say(f"no pude generar un título: {e!r}", chat="no pude generar un título, prueba otra vez")
                return
            self._title_proposal = (title, self.clock())
            say(f"propuesta: {title} — !papoi titulo ok para ponerla")
        elif len(args) == 1 and sub == "ok":
            pending = self._valid_proposal()
            if pending is None:
                say("no hay ninguna propuesta vigente: pide una con !papoi titulo generar")
            elif await self._apply_title(pending, say):
                self._title_proposal = None
        elif len(rest) > titles.MAX_TITLE:
            say(f"el título tiene {len(rest)} caracteres y Twitch admite {titles.MAX_TITLE}")
        else:
            await self._apply_title(rest, say)

    def _valid_proposal(self) -> str | None:
        p = self._title_proposal
        return p[0] if p and self.clock() - p[1] <= TITLE_PROPOSAL_S else None

    async def generate_title(self, idea: str = "") -> str:
        """Un título con el estilo del canal. Ocupa el modelo ~1 s: la moderación espera ese rato."""
        examples = list(dict.fromkeys([*self.cfg.titulo.ejemplos, *self.store.recent_titles(TITLE_EXAMPLES)]))
        prompt = await self.llm.apply_template(titles.messages(self.game, idea, examples))
        seen = {e.lower() for e in examples}
        for _ in range(2):
            start = time.monotonic()
            try:
                text = await self.llm.generate(prompt)
            except GenerationTruncated:
                continue
            log.info("título generado en %.0f ms", (time.monotonic() - start) * 1000)
            if (title := titles.clean(text)) and title.lower() not in seen:
                return title
        raise RuntimeError("el modelo no dio un título válido")

    async def _apply_title(self, title: str, say) -> bool:
        if not self.channel_ready:
            say(self.channel_error)
            return False
        try:
            await self.twitch.set_title(title)
        except Exception as e:
            say(f"no pude cambiar el título: {e!r}", chat="no pude cambiar el título")
            return False
        self.title = title
        self.store.add_title(title, now=self.clock(), keep=TITLE_HISTORY)
        say(f"título cambiado: {title}")
        return True

    async def _purge_hourly(self) -> None:
        while True:
            await asyncio.sleep(3600)
            self.store.purge(self.cfg.bot.retention_days)
            self.chatlog.purge()

    async def _refresh_emotes(self) -> None:
        first = True
        while True:
            await self.load_emotes(announce=first)
            first = False
            await asyncio.sleep(EMOTES_REFRESH_S)

    async def load_emotes(self, announce: bool = False) -> None:
        try:
            counts, failed = await self.emotes.load(self.twitch.broadcaster_id)
        except Exception as e:
            log.warning("no se pudieron cargar los emotes: %r", e)
            return
        if announce or failed:
            detail = ", ".join(f"{k} {v}" for k, v in counts.items())
            extra = f" (fallaron: {', '.join(failed)})" if failed else ""
            self.alerts.send("info", f"emotes de terceros cargados: {len(self.emotes.names)} ({detail}){extra}")

    # ---------- chat ----------

    def _chat(self, text: str) -> None:
        """Escribe en el chat sin bloquear: el worker no espera a Twitch."""
        if not self.cfg.bot.chat:
            return
        task = asyncio.create_task(self._say(text))
        self._chat_tasks.add(task)
        task.add_done_callback(self._chat_tasks.discard)

    async def _say(self, text: str) -> None:
        try:
            await self.twitch.say(text)
        except Exception as e:  # nunca se avisa de esto en el chat, para no entrar en bucle
            log.warning("no se pudo escribir en el chat: %r", e)

    async def flush_chat(self) -> None:
        if self._chat_tasks:
            await asyncio.gather(*self._chat_tasks, return_exceptions=True)

    def _notice_allowed(self, user_id: str) -> bool:
        now = time.monotonic()
        while self._notice_times and now - self._notice_times[0] > NOTICE_WINDOW_S:
            self._notice_times.popleft()
        if len(self._notice_times) >= NOTICE_MAX or now - self._notice_by_user.get(user_id, -1e9) < NOTICE_USER_COOLDOWN_S:
            return False
        self._notice_times.append(now)
        self._notice_by_user[user_id] = now
        return True

    # ---------- entrada ----------

    async def on_message(self, msg: ChatMsg) -> None:
        msg = replace(msg, queued=time.monotonic())
        self.chatlog.write({
            "t": "msg", "id": msg.id, "user_id": msg.user_id, "login": msg.login, "badges": sorted(msg.badges),
            "texto": msg.raw or msg.text, "responde_a": [msg.reply_to.user, msg.reply_to.text] if msg.reply_to else None,
            "juego": self.game or None,
        })
        if msg.user_id == self.twitch.bot_id:
            self.ctx.add_own(msg)  # sus respuestas lo ven para seguir el hilo; la moderación, no
            return
        # Solo el broadcaster y los mods ejecutan comandos. De cualquier otro, "!papoi ..." es un mensaje normal.
        if msg.privileged and (cmd := parse_command(msg.text)):
            await self.run_command(msg, *cmd)
            return
        self.vip.on_message(msg.user_id, msg.login, msg.badges, msg.privileged)  # asistencia: cuenta todo, emotes también
        if msg.bits:
            self.thanks.on_bits(msg.login, msg.bits)
        # Comandos públicos: el de un mod se responde ya; el de cualquier otro, solo si su mensaje pasa la
        # moderación (la respuesta puede repetir su texto con {touser} o {args}).
        command = msg if msg.text.startswith("!") else None
        if command and msg.privileged:
            self._spawn(self.public_command(command))
            command = None
        self.counts["vistos"] += 1
        s = self.emotes.strip(msg.text)
        if not s.text:
            if command:
                self._spawn(self.public_command(command))
            return  # solo emotes: no hay nada que revisar
        msg = self.ctx.add(replace(msg, text=s.text, emote_shaped=s.emote_shaped))
        if self._was_allowed(msg) or self._song_link_only(msg):
            if command:
                self._spawn(self.public_command(command))
            return  # PapoiBot lo aprobó en AutoMod hace un momento, o es un !sr con solo un enlace
        if command:
            self._cmd_waiting[msg.id] = command
        elif not msg.text.startswith("!") and self._wants_reply(msg):
            self._reply_waiting[msg.id] = msg
        key = self.waves.observe(msg.user_id, msg.text)
        self._pending += 1
        self._idle.clear()
        v = self.waves.reusable(key)
        if v is not None and v.confidence >= self.policy.umbrales.borrar:
            self._spawn(self._serve(msg))  # oleada que se borra: no espera detrás de mensajes que necesitan al modelo
        else:
            self.queue.put_nowait(msg)

    async def on_held(self, msg: ChatMsg) -> None:
        """Mensaje retenido por AutoMod (todavía no lo ve nadie)."""
        msg = replace(msg, queued=time.monotonic(), held=True)
        self.chatlog.write({"t": "retenido", "id": msg.id, "user_id": msg.user_id, "login": msg.login,
                            "texto": msg.raw or msg.text})
        self._pending += 1
        self._idle.clear()
        self.queue.put_nowait(msg)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._bg_tasks.add(task)
        task.add_done_callback(self._bg_tasks.discard)

    async def idle(self) -> None:
        """Espera a que no quede ningún mensaje por procesar."""
        await self._idle.wait()

    async def worker(self) -> None:
        while True:
            msg = await self.queue.get()
            try:
                await self._serve(msg)
            finally:
                self.queue.task_done()

    async def _serve(self, msg: ChatMsg) -> None:
        """Procesa msg y después, en orden, los mensajes de su autor que llegaron mientras tanto.

        Dos workers nunca procesan a la vez al mismo autor: cada mensaje se juzga con los anteriores
        de su autor ya decididos y, si se borraron, fuera del contexto. El worker que encuentra al
        autor ocupado deja el mensaje en su buzón y sigue con otros autores.
        """
        mailbox = self._busy.get(msg.user_id)
        if mailbox is not None:
            mailbox.append(msg)
            return
        mailbox = self._busy[msg.user_id] = deque()
        try:
            await self._handle(msg)
            while mailbox:
                await self._handle(mailbox.popleft())
        finally:
            del self._busy[msg.user_id]  # sin await entre el último "while mailbox" y aquí: nadie añade en medio

    async def _handle(self, msg: ChatMsg) -> Decision | None:
        d = None
        try:
            d = await (self.process_held(msg) if msg.held else self.process(msg))
            return d
        except Exception as e:
            log.exception("error procesando %s", msg.id)
            try:
                self.alerts.send("error", f"error procesando un mensaje de @{msg.login}: {e!r}")
            except Exception:  # un aviso fallido nunca debe matar al worker
                log.exception("no se pudo avisar del error")
            return None
        finally:
            # Comando público a la espera: se responde si el mensaje no se marcó. Sin revisar (None: fallo
            # abierto o error), solo si la respuesta no repite lo que escribió: así nadie hace que el bot
            # diga un insulto atrasando la cola o tirando el modelo.
            if (cmd := self._cmd_waiting.pop(msg.id, None)) is not None and (d is None or d.kind is Kind.NONE):
                self._spawn(self.public_command(cmd, reviewed=d is not None))
            # Mención al bot: solo se contesta si su mensaje se revisó y no se marcó.
            if (m := self._reply_waiting.pop(msg.id, None)) is not None and d is not None and d.kind is Kind.NONE:
                self._spawn(self.reply(m))
            self._pending = max(0, self._pending - 1)
            if not self._pending:
                self._idle.set()

    # ---------- núcleo ----------

    def _exempt(self, msg: ChatMsg) -> str:
        """Motivo por el que a este autor nunca se le borra; vacío si se le puede borrar."""
        if msg.privileged:
            return "autor mod/broadcaster, Twitch no permite borrarle"
        # Los VIP que dio el bot se moderan como cualquiera: los ganó escribiendo, no por confianza.
        if ("vip" in msg.badges and not self.vip.is_auto(msg.user_id)) or msg.user_id in self.trusted:
            return "autor de confianza (VIP o lista), solo aviso"
        return ""

    def _input(self, msg: ChatMsg, snap: Snapshot, author_recent: list[str]) -> ClassifyInput:
        return ClassifyInput(
            author=msg.login, text=msg.text, channel_context=snap.channel, author_recent=author_recent,
            reply_to=msg.reply_to, game=self.game or None, title=self.title or None,
        )

    async def _classify(self, msg: ChatMsg, inp: ClassifyInput) -> Verdict | None:
        """None si el modelo falla: el mensaje pasa sin revisar (fallo abierto)."""
        try:
            try:
                v = await self.classifier.classify(inp)
            except httpx.HTTPStatusError as e:
                if e.response.status_code >= 500:
                    raise
                # Rechazada (p. ej. un contexto lleno de spam que no cabe): se juzga el mensaje solo.
                v = await self.classifier.classify(ClassifyInput(author=inp.author, text=inp.text, game=inp.game, title=inp.title))
        except httpx.HTTPError as e:
            self._unreviewed(msg, "modelo")
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code < 500:
                # Rechazó esta petición (p. ej. contexto demasiado largo), pero el modelo sigue vivo.
                now = time.monotonic()
                if now - self._last_reject_alert > 60:
                    self._last_reject_alert = now
                    self.alerts.send("error", f"el modelo rechazó una petición ({e.response.status_code}); ese mensaje pasa sin revisar")
                return None
            if not self.llm_down:
                self.llm_down = True
                self.alerts.send("error", f"el modelo no responde ({e!r}). Los mensajes pasan sin revisar hasta que vuelva.")
                self._chat("PapoiBot: revisión automática en pausa, los mods siguen aquí")
            return None
        if self.llm_down:
            self.llm_down = False
            self.alerts.send("info", "el modelo volvió a responder", discord=True)
            self._chat("PapoiBot: revisión automática activa otra vez")
        return v

    def _unreviewed(self, msg: ChatMsg, why: str) -> None:
        self.counts["sin_revisar"] += 1
        self.chatlog.write({"t": "veredicto", "id": msg.id, "login": msg.login, "accion": "sin_revisar", "motivo": why})

    async def process(self, msg: ChatMsg) -> Decision | None:
        start = time.monotonic()
        if start - msg.ts > self.cfg.bot.max_queue_age_s:
            self._unreviewed(msg, "cola")
            if start - self._last_backlog_alert > 60:
                self._last_backlog_alert = start
                self.alerts.send("error", f"la cola va atrasada ({self.queue.qsize()} pendientes): dejo pasar mensajes sin revisar")
            return None

        snap = self.ctx.snapshot(msg)
        # Un mensaje que solo tiene palabras con forma de emote se juzga solo: sin los mensajes previos
        # del autor ni fragmentos, para que un insulto anterior no lo contagie.
        author_recent = [] if msg.emote_shaped else [m.text for m in snap.author_recent]
        key = self.waves.key(msg.text)
        v = self.waves.reusable(key)
        wave = v is not None
        if not wave:
            v = await self._classify(msg, self._input(msg, snap, author_recent))
            if v is None:
                return None
            self.waves.remember(key, v)
        else:
            self.counts["oleada"] += 1
        t = self._timings(msg, start, None if wave else v)

        fragment_ids: list[str] = []
        if not wave and not msg.emote_shaped and (n := fragment_count(author_recent, msg.text)):
            fragment_ids = [m.id for m in snap.author_recent[-n:]]
        now = self.clock()
        strikes = self.store.active_strikes(msg.user_id, self.policy.strikes.caducan_horas, shadow=self.shadow, now=now)
        incident = self.store.open_incident(msg.user_id, self.cfg.bot.author_window_s, shadow=self.shadow, now=now)
        d = decide(v, self.policy, message_id=msg.id, fragment_ids=fragment_ids, exempt=self._exempt(msg),
                   active_strikes=strikes, open_incident=incident is not None)
        if wave and v.confidence >= self.policy.umbrales.avisar and self.waves.first_alert(key):
            self.alerts.send("aviso", f"oleada: {self.waves.size(key)} cuentas mandan {msg.text[:80]!r} → "
                                      f"{v.category} {v.confidence:.0%}. Reutilizo el veredicto para todas.")

        context = {
            "canal": [[c.user, c.text] for c in snap.channel],
            "autor": author_recent,
            "responde_a": [msg.reply_to.user, msg.reply_to.text] if msg.reply_to else None,
            "juego": self.game,
        }
        if d.kind is Kind.NONE:
            self._log_verdict(msg, v, d.kind.value, context, t, wave)
            return d
        if d.kind is Kind.ALERT:
            self.counts["avisos"] += 1
            self._record(msg, v, d, context, t, action=d.kind.value)
            self._log_verdict(msg, v, d.kind.value, context, t, wave)
            self.alerts.send("aviso", f"@{msg.login}: {msg.text!r} → {d.reason}", discord=None if not wave else False)
            return d

        # Borrar. Primero se saca del contexto (también en sombra, para simular lo que pasaría de verdad),
        # antes de cualquier await, para que ningún otro mensaje lo vea.
        self.ctx.remove(d.delete_ids)
        desc = f"@{msg.login}: {msg.text!r} → {v.category} {v.confidence:.0%}, strike {d.strike}"
        if not d.new_strike:
            desc += " (misma ráfaga)"
        if d.timeout_s:
            desc += f", timeout {d.timeout_s} s"
        if len(d.delete_ids) > 1:
            desc += f", {len(d.delete_ids)} mensajes"
        quiet = False if wave else None  # en una oleada, solo terminal: el aviso a Discord es uno por oleada

        if self.shadow:  # no se toca Twitch, pero el strike de sombra cuenta para simular la escalada
            self.counts["borrados_sombra"] += 1
            flag_id = self._record(msg, v, d, context, t, action=d.kind.value, strike_id=incident)
            if d.new_strike:
                self.store.add_strike(msg.user_id, msg.login, flag_id, shadow=True, now=now)
            self._log_verdict(msg, v, d.kind.value, context, t, wave)
            self.alerts.send("sombra", "(no se borró) " + desc, discord=quiet)
            return d

        deleted, t["borrado"] = await self._delete(d, msg)
        t["total"] = round((t.get("twitch") or 0) + _ms(time.monotonic() - msg.ts), 1)
        self.metrics.add("total", t["total"])
        if not deleted:  # p. ej. un mod ya lo borró: sin strike ni timeout
            self._record(msg, v, d, context, t, action="borrar_fallido")
            self._log_verdict(msg, v, "borrar_fallido", context, t, wave)
            return d
        self.counts["borrados"] += 1
        flag_id = self._record(msg, v, d, context, t, action=d.kind.value, strike_id=incident)
        if d.new_strike:
            self.store.add_strike(msg.user_id, msg.login, flag_id, shadow=False, now=now)
            if self.vip.is_auto(msg.user_id):
                self._spawn(self.vip.on_strike(msg.user_id, msg.login))
        if d.timeout_s:
            try:
                async with self._helix:
                    await self.twitch.timeout(msg.user_id, d.timeout_s, d.reason)
            except Exception as e:
                self.alerts.send("error", f"Twitch rechazó el timeout de @{msg.login}: {e!r}")
        self._log_verdict(msg, v, d.kind.value, context, t, wave)
        self.alerts.send("borrar", desc, discord=quiet)
        if not wave and self._notice_allowed(msg.user_id):
            notice = f"@{msg.login}, borré tu mensaje ({v.category}). Strike {d.strike}"
            if d.timeout_s:
                notice += f", timeout {_duration(d.timeout_s)}"
            self._chat(notice + ".")
        return d

    async def _delete(self, d: Decision, msg: ChatMsg) -> tuple[bool, float]:
        """Borra los mensajes. (True si Twitch borró el mensaje objetivo, que va al final de delete_ids; ms)."""
        async def one(mid: str) -> None:
            async with self._helix:
                await self.twitch.delete(mid)

        t0 = time.monotonic()
        results = await asyncio.gather(*(one(mid) for mid in d.delete_ids), return_exceptions=True)
        ms = _ms(time.monotonic() - t0)
        self.metrics.add("borrado", ms)
        for r in results:
            if isinstance(r, Exception):
                self.alerts.send("error", f"Twitch rechazó borrar un mensaje de @{msg.login}: {r!r}")
        return not isinstance(results[-1], Exception), ms

    def _timings(self, msg: ChatMsg, start: float, v: Verdict | None) -> dict:
        t: dict = {}
        if msg.sent_at and msg.recv_wall:
            t["twitch"] = _ms(msg.recv_wall - msg.sent_at)
        if msg.queued:
            t["bucle"] = _ms(msg.queued - msg.ts)
        t["cola"] = _ms(start - (msg.queued or msg.ts))
        if v is not None:
            t["modelo"] = round(v.latency_ms, 1)
            t["prompt_n"], t["cache_n"] = v.prompt_n, v.cache_n
        t["decision"] = _ms(time.monotonic() - msg.ts)
        for stage in ("twitch", "bucle", "cola", "modelo", "decision"):
            self.metrics.add(stage, t.get(stage))
        return t

    def _record(self, msg: ChatMsg, v: Verdict, d: Decision, context: dict, t: dict, *, action: str,
                strike_id: int | None = None) -> int:
        return self.store.record_flag(
            message_id=msg.id, user_id=msg.user_id, login=msg.login, text=msg.text, context=context,
            category=v.category, confidence=v.confidence, probs=v.probs, action=action,
            shadow=self.shadow, timeout_s=d.timeout_s if action == Kind.DELETE.value else 0,
            latency_ms=v.latency_ms, strike_id=strike_id, timings=t, now=self.clock(),
        )

    def _log_verdict(self, msg: ChatMsg, v: Verdict, action: str, context: dict, t: dict, wave: bool) -> None:
        self.counts["revisados"] += 1
        self.chatlog.write({
            "t": "veredicto", "id": msg.id, "login": msg.login, "texto": msg.text, "etiqueta": v.label,
            "categoria": v.category, "conf": round(v.confidence, 4), "masa": round(v.label_mass, 4),
            "accion": action, "sombra": self.shadow, "oleada": wave, "forma_emote": msg.emote_shaped,
            "contexto": context["canal"], "previos": context["autor"], "responde_a": context["responde_a"],
            "juego": context["juego"] or None, "tiempos": t,
        })

    # ---------- AutoMod ----------

    def _was_allowed(self, msg: ChatMsg) -> bool:
        now = time.monotonic()
        for k in [k for k, ts in self._allowed.items() if now - ts > ALLOWED_MEMORY_S]:
            del self._allowed[k]
        return msg.id in self._allowed or f"{msg.user_id}:{normalize(msg.text).normalized}" in self._allowed

    async def process_held(self, msg: ChatMsg) -> None:
        start = time.monotonic()
        if start - msg.ts > HELD_MAX_AGE_S:
            self._unreviewed(msg, "cola")
            return
        snap = self.ctx.snapshot(msg)
        v = await self._classify(msg, self._input(msg, snap, [m.text for m in snap.author_recent]))
        if v is None:
            return  # queda para los mods, como sin PapoiBot
        action = decide_held(v, self.policy)
        if action is HeldAction.DENY and self._exempt(msg):
            action = HeldAction.MODS
        context = {"canal": [[c.user, c.text] for c in snap.channel], "autor": [m.text for m in snap.author_recent],
                   "responde_a": None, "juego": self.game}
        t = self._timings(msg, start, v)
        self.store.record_flag(
            message_id=msg.id, user_id=msg.user_id, login=msg.login, text=msg.text, context=context,
            category=v.category, confidence=v.confidence, probs=v.probs, action=action.value, shadow=self.shadow,
            timeout_s=0, latency_ms=v.latency_ms, timings=t, now=self.clock(),
        )
        self._log_verdict(msg, v, action.value, context, t, wave=False)
        desc = f"AutoMod retuvo a @{msg.login}: {msg.text!r} → {v.category} {v.confidence:.0%}"
        if action is HeldAction.MODS:
            self.alerts.send("aviso", desc + ". Lo decide un mod.")
            return
        allow = action is HeldAction.ALLOW
        if self.shadow:
            self.alerts.send("sombra", f"(no se tocó) {desc}. Lo {'aprobaría' if allow else 'rechazaría'}.")
            return
        try:
            async with self._helix:
                await self.twitch.resolve_held(msg.id, allow=allow)
        except Exception as e:  # un mod ya lo resolvió o caducó
            self.alerts.send("info", f"AutoMod: no pude {'aprobar' if allow else 'rechazar'} el mensaje de "
                                     f"@{msg.login} (¿ya lo resolvió un mod?): {e!r}")
            return
        self.counts["automod_aprobados" if allow else "automod_rechazados"] += 1
        if allow:
            now = time.monotonic()
            self._allowed[msg.id] = now
            self._allowed[f"{msg.user_id}:{normalize(msg.text).normalized}"] = now
        self.alerts.send("info" if allow else "borrar", f"{desc}. {'Aprobado' if allow else 'Rechazado'}.",
                         discord=None if allow else True)

    # ---------- comandos ----------

    def _mod_say(self, msg: ChatMsg):
        """Respuesta a un comando de mod: terminal y Discord, y en el chat con el prefijo "PapoiBot:"."""
        def say(text: str, chat: str | None = None) -> None:
            self.alerts.send("info", f"[{msg.login}] {text}", discord=True)
            self._chat(f"PapoiBot: {chat or text}")
        return say

    async def run_command(self, msg: ChatMsg, name: str, args: list[str]) -> None:
        say = self._mod_say(msg)
        hours = self.policy.strikes.caducan_horas
        if name == "shadow" and args and args[0] in ("on", "off"):
            self.shadow = args[0] == "on"
            say("modo sombra activado: no se borra nada" if self.shadow else "modo sombra desactivado: se borra de verdad")
        elif name == "status":
            m = self.metrics
            say(
                f"sombra={'sí' if self.shadow else 'no'} | modelo={'caído' if self.llm_down else 'ok'} | "
                f"cola={self.queue.qsize()} | decisión p50/p95={m.p50('decision'):.0f}/{m.p95('decision'):.0f} ms | "
                f"borrado total p50/p95={m.p50('total'):.0f}/{m.p95('total'):.0f} ms | "
                f"desde el inicio: {self.store.stats(self.started) or 'sin acciones'}"
            )
            self.alerts.send("info", m.line(), discord=True)
        elif name == "stats":
            c = self.counts
            mins = (time.time() - self.started) / 60
            say(f"en {mins:.0f} min: {c['vistos']} mensajes, {c['revisados']} revisados, {c['sin_revisar']} sin revisar, "
                f"{c['borrados']} borrados, {c['borrados_sombra']} en sombra, {c['avisos']} avisos, "
                f"{c['oleada']} en oleadas, AutoMod {c['automod_aprobados']} aprobados/{c['automod_rechazados']} rechazados")
        elif name == "reload":
            try:
                policy = load_policy(self.policy_path)
                clf = Classifier(policy, self.llm)
                await clf.setup()
            except Exception as e:
                say(f"policy.yaml tiene un error, sigo con la anterior: {e}", chat="la política tiene un error, sigo con la anterior")
                return
            self.policy, self.classifier = policy, clf
            self.waves.clear()  # los veredictos guardados eran de la política anterior
            await self.load_emotes()
            if err := self.load_cmd_file():
                say(f"política recargada; {self.cfg.comandos.archivo} tiene un error, sigo con los comandos "
                    f"anteriores: {err}", chat=f"política recargada; {self.cfg.comandos.archivo} tiene un error")
            else:
                n = len(self.cmds.names(mods=True))
                say(f"política y comandos recargados ({n} en {self.cfg.comandos.archivo})")
        elif name == "undo" and args:
            await self.undo(args[0], say)
        elif name == "perdonar" and args:
            n, user_id = self.store.revoke_active(args[0], hours, shadow=self.shadow, now=self.clock())
            if not n:
                say(f"@{args[0]} no tiene strikes vigentes")
                return
            if not self.shadow and user_id:
                try:
                    await self.twitch.untimeout(user_id)
                except Exception as e:  # no tenía timeout o ya terminó
                    log.info("unban de %s: %s", args[0], e)
            say(f"perdoné a @{args[0]}: {n} strike{'s' if n > 1 else ''} retirado{'s' if n > 1 else ''}")
        elif name == "strikes" and args:
            c = self.store.strike_counts(args[0], hours, now=self.clock())
            say(f"@{args[0]}: {c['real']} strikes vigentes en modo real, {c['sombra']} en sombra (caducan a las {hours:g} h)")
        elif name == "confiar" and args:
            user_id = await self.twitch.user_id(args[0])
            if not user_id:
                say(f"no encontré a @{args[0]}")
                return
            self.store.trust(user_id, args[0], msg.login, now=self.clock())
            self.trusted.add(user_id)
            say(f"@{args[0]} es de confianza: solo aviso, nunca borro sus mensajes")
        elif name in ("categoria", "categoría"):
            await self.category_command(args, say)
        elif name in ("titulo", "título"):
            await self.title_command(msg, args, say)
        elif name == "cmd":
            self.cmd_command(msg, say)
        elif name == "vip":
            await self.vip_command(args, say)
        elif name == "desconfiar" and args:
            user_id = self.store.untrust(args[0])
            if not user_id:
                say(f"@{args[0]} no estaba en la lista de confianza")
                return
            self.trusted.discard(user_id)
            say(f"@{args[0]} ya no está en la lista de confianza")
        else:
            say(HELP)

    async def vip_command(self, args: list[str], say) -> None:
        """!papoi vip [usuario | excluir|incluir|olvidar usuario]."""
        sub = args[0].lower() if args else ""
        if sub in ("excluir", "incluir", "olvidar"):
            if len(args) < 2:
                say(f"uso: !papoi vip {sub} <usuario>")
                return
            login = args[1]
        elif args:
            sub, login = "ver", args[0]
        else:
            say(await self.vip.summary())
            return
        user_id = self.store.vip_find(login)
        if user_id is None and sub == "excluir":
            user_id = await self.twitch.user_id(login)
        if user_id is None:
            say(f"no tengo datos de @{login}" if sub != "excluir" else f"no encontré a @{login}")
            return
        if sub == "ver":
            say(self.vip.describe(user_id, login))
        elif sub == "excluir":
            say(await self.vip.exclude(user_id, login))
        elif sub == "incluir":
            say(self.vip.include(user_id, login))
        else:
            say(await self.vip.forget(user_id, login))

    # ---------- comandos públicos ----------

    def load_cmd_file(self) -> str | None:
        """(Re)carga comandos.yaml. Si tiene un error se quedan los comandos anteriores y se devuelve el error."""
        try:
            self.cmds = load_commands(self.cmd_path)
        except Exception as e:
            return str(e)
        return None

    def cmd_command(self, msg: ChatMsg, say) -> None:
        """!papoi cmd add|edit|del|list !nombre [texto]: comandos de texto creados desde el chat."""
        file = self.cfg.comandos.archivo
        # El texto sale tal cual (con emotes y @): parse_command quita las @.
        parts = (msg.raw or msg.text).strip().split(None, 4)
        sub = parts[2].lower() if len(parts) > 2 else ""
        if sub == "list":
            say(f"del chat: {' '.join(f'!{n}' for n in self.custom) or 'ninguno'} | "
                f"de {file}: {' '.join(f'!{n}' for n in self.cmds.names(mods=True)) or 'ninguno'}")
            return
        if sub not in ("add", "edit", "del") or len(parts) < 4:
            say("uso: !papoi cmd add|edit !nombre texto | del !nombre | list")
            return
        name = cmd_name(parts[3])
        text = parts[4].strip() if len(parts) == 5 else ""
        in_file = name in self.cmds.commands
        if sub == "del":
            if self.store.delete_command(name):
                self.custom.pop(name, None)
                say(f"!{name} borrado" + (f" (queda el de {file})" if in_file else ""))
            else:
                say(f"!{name} está en {file}: bórralo ahí" if in_file else f"!{name} no existe")
            return
        if not VALID_NAME.match(name) or name in BUILTINS or name == "papoi":
            say(f"!{name} no se puede usar: es un comando del bot o tiene caracteres no válidos")
            return
        if not text:
            say(f"falta el texto: !papoi cmd {sub} !{name} <texto>")
            return
        exists = name in self.custom or in_file
        if sub == "add" and exists:
            say(f"!{name} ya existe: usa !papoi cmd edit")
            return
        if sub == "edit" and not exists:
            say(f"!{name} no existe: usa !papoi cmd add")
            return
        self.store.set_command(name, text, msg.login, now=self.clock())
        self.custom[name] = text
        say(f"!{name} {'creado' if sub == 'add' else 'cambiado'}" + (f" (manda sobre el de {file})" if in_file else ""))

    def _song_link_only(self, msg: ChatMsg) -> bool:
        """!sr con un enlace de canción y nada más: no hay texto que juzgar, y el modelo confunde con spam
        los parámetros de rastreo de YouTube (?pp=ygUU…)."""
        parts = msg.text.split()
        return (self.songs is not None and len(parts) == 2 and BUILTINS.get(cmd_name(parts[0])) == "sr"
                and is_song_link(parts[1]))

    # ---------- respuestas a menciones ----------

    def _wants_reply(self, msg: ChatMsg) -> bool:
        """Etiqueta al bot (@bot) o responde a un mensaje suyo, y las respuestas están activas."""
        if not (self.cfg.respuestas.enabled and self.cfg.bot.chat):
            return False
        bot = self.twitch.bot_login or ""
        to_bot = msg.reply_to is not None and bool(bot) and msg.reply_to.user.lower() == bot.lower()
        return to_bot or replies.mentions(msg.text, bot)

    async def reply(self, msg: ChatMsg) -> None:
        """Contesta con el modelo a quien mencionó al bot (su mensaje ya pasó la moderación).

        La respuesta también pasa por el clasificador antes de enviarse. Cualquier fallo se descarta en
        silencio: nunca cuenta como caída del modelo ni avisa a nadie.
        """
        r = self.cfg.respuestas
        if r.solo_en_directo and not self.live and not msg.privileged:  # los mods pueden probarlo fuera de directo
            return
        now = time.monotonic()
        last = self._replied
        if not msg.privileged and (now - last.get("", -1e9) < r.cooldown_s
                                   or now - last.get(msg.user_id, -1e9) < r.cooldown_usuario_s):
            return  # los mods no esperan, como en los comandos
        last[""] = last[msg.user_id] = now
        try:  # la moderación va primero: con cola, no se responde
            await asyncio.wait_for(self._idle.wait(), REPLY_WAIT_S)
        except TimeoutError:
            log.info("sin respuesta para %s: la moderación tiene cola", msg.login)
            return
        bot = self.twitch.bot_login
        channel = self.ctx.recent(msg, self.cfg.bot.channel_context)
        said = {(replies.clean(c.text, bot) or "").lower() for c in channel if c.user.lower() == bot.lower()}
        try:
            prompt = await self.llm.apply_template(replies.messages(
                bot, r.personalidad, msg.login, msg.text, channel=channel, reply_to=msg.reply_to, game=self.game,
                title=self.title, examples=r.ejemplos, abusive=replies.abusive(msg.text)))
            text = None
            for _ in range(2):  # si repite palabras o algo que ya dijo, se pide otra; si vuelve a fallar, no contesta
                start = time.monotonic()
                candidate = replies.clean(await self.llm.generate(prompt, max_tokens=r.max_tokens, temperature=0.8), bot)
                log.info("respuesta para %s generada en %.0f ms", msg.login, (time.monotonic() - start) * 1000)
                if candidate and not replies.repetitive(candidate) and candidate.lower() not in said:
                    text = candidate
                    break
                log.warning("respuesta para %s descartada (vacía, con enlace o repetida): %r", msg.login, candidate)
            if text is None:
                return
            v = await self.classifier.classify(ClassifyInput(author=bot, text=text, game=self.game or None,
                                                             title=self.title or None))
        except Exception as e:  # incluye GenerationTruncated: mejor nada que media frase
            log.warning("no pude responder a %s: %r", msg.login, e)
            return
        if v.confidence >= self.policy.umbrales.avisar or self.thanks.blocked(text):
            log.warning("respuesta para %s descartada (%s %.0f%%): %r", msg.login, v.category, v.confidence * 100, text)
            return
        self._chat(replies.address(text, msg.login))

    async def public_command(self, msg: ChatMsg, reviewed: bool = True) -> None:
        """!followage, !discord...: para todo el chat. Un "!algo" que no es un comando se ignora.

        reviewed=False: el mensaje pasó sin revisar y no se contesta nada que repita lo que escribió.
        """
        parts = msg.text.split()
        name = cmd_name(parts[0]) if parts else ""
        args = [p.lstrip("@") for p in parts[1:]]
        builtin = BUILTINS.get(name)
        if builtin in SONG_CMDS and self.songs is None:
            return  # sin [spotify] activado, como si no existieran
        custom = None if builtin else self.custom.get(name)
        text_cmd = None if builtin or custom is not None else self.cmds.commands.get(name)
        if not builtin and custom is None and text_cmd is None:
            return
        mod = msg.privileged
        if not mod and (builtin in MODS_ONLY or (text_cmd and text_cmd.mods_only)):
            return
        if not reviewed and self._repeats_input(msg, builtin, custom if custom is not None else text_cmd):
            log.info("!%s de %s sin respuesta: su mensaje no se revisó y la respuesta repetiría su texto",
                     name, msg.login)
            return
        cooldown = self.cfg.comandos.cooldown_s
        if text_cmd and text_cmd.cooldown_s is not None:
            cooldown = text_cmd.cooldown_s
        # !sr tiene su propia espera por persona: con la de todo el canal se perderían peticiones
        if not mod and builtin != "sr" and not self.cooldowns.ready(builtin or (text_cmd.name if text_cmd else name),
                                                                     cooldown):
            return
        try:
            if builtin:
                await self._builtin(builtin, msg, args)
            else:
                self._chat(self._fill(custom if custom is not None else text_cmd.response, msg, args))
        except Exception as e:  # Twitch no respondió: el comando simplemente no contesta
            log.warning("!%s de %s falló: %r", name, msg.login, e)

    @staticmethod
    def _repeats_input(msg: ChatMsg, builtin: str | None, cmd: str | TextCommand | None) -> bool:
        """True si la respuesta copiaría al chat algo que el usuario escribió después del comando."""
        if len((msg.raw or msg.text).split(None, 1)) < 2:
            return False  # solo el comando: no hay texto suyo que repetir
        if builtin:
            # "<login> no sigue a…" y la canción que encontró su búsqueda; los demás no copian lo que escribió
            return builtin in ("followage", "sr")
        return repeats_user_text(cmd.response if isinstance(cmd, TextCommand) else cmd or "")

    def _fill(self, template: str, msg: ChatMsg, args: list[str]) -> str:
        rest = (msg.raw or msg.text).strip().split(None, 1)
        return render(template, user=msg.login, touser=args[0] if args else msg.login,
                      args=rest[1] if len(rest) == 2 else "", game=self.game, title=self.title)

    async def _builtin(self, name: str, msg: ChatMsg, args: list[str]) -> None:
        chan = self.twitch.channel_name
        if name == "comandos":
            builtins = ["followage", "uptime", "title", "category", "nickname"] + (["so"] if msg.privileged else [])
            if self.songs:
                builtins += ["sr", "cancion", "cola"] + (["skip", "prev", "pause", "play", "volumen"]
                                                         if msg.privileged else [])
            names = dict.fromkeys([*builtins, *self.custom, *self.cmds.names(mods=msg.privileged)])
            self._chat("Comandos: " + " ".join(f"!{n}" for n in names))
        elif name == "followage":
            login = args[0] if args else msg.login
            if login.lower() == self.cfg.twitch.channel.lower():
                self._chat(f"{chan} es el canal 😄")
                return
            user_id = await self.twitch.user_id(login) if args else msg.user_id
            since = await self.twitch.follow_since(user_id) if user_id else None
            if since is None:  # sin repetir lo que escribió si ese usuario no existe
                self._chat(f"{login} no sigue a {chan}" if user_id else "no encontré a ese usuario")
            else:
                self._chat(f"{login} sigue a {chan} desde hace {hace(self.clock() - since.timestamp())} "
                           f"({since.astimezone():%d/%m/%Y})")
        elif name == "uptime":
            started = await self.twitch.stream_started()
            self._chat(f"{chan} lleva {hace(self.clock() - started.timestamp())} en directo" if started
                       else f"{chan} no está en directo")
        elif name == "title":
            if msg.privileged and args:  # un mod lo cambia, como !papoi titulo <texto>
                rest = (msg.raw or msg.text).strip().split(None, 1)[1].strip()
                await self.title_command(msg, args, self._mod_say(msg), rest=rest)
            else:
                self._chat(f"Título: {self.title or '(sin título)'}")
        elif name == "category":
            if msg.privileged and args:  # un mod la cambia, como !papoi categoria <nombre>
                await self.category_command(args, self._mod_say(msg))
            else:
                self._chat(f"Categoría: {self.game or '(sin categoría)'}")
        elif name == "nickname":
            query = " ".join(args) if args else self.game
            if nick := (self.cmds.nickname(query) if query else None):
                self._chat(f"Nick de {chan} en {nick.game}: {nick.nick}")
                return
            listed = " | ".join(f"{n.game}: {n.nick}" for n in self.cmds.nicknames if n.nick)
            missing = "No tengo ese juego. " if args else ""  # sin repetir lo que escribió
            self._chat(f"{missing}Nicks de {chan}: {listed}" if listed else "Todavía no hay nicks configurados")
        elif name in SONG_CMDS:
            rest = msg.text.strip().split(None, 1)
            await self.songs.handle(name, msg, args, rest[1].strip() if len(rest) == 2 else "")
        elif name == "so":
            if not args:
                self._chat("uso: !so @canal")
                return
            user_id = await self.twitch.user_id(args[0])
            if not user_id:
                self._chat(f"no encontré a {args[0]}")
                return
            display, game = await self.twitch.channel_info_of(user_id)
            self._chat(render(self.cfg.comandos.so, user=display or args[0], login=args[0].lower(),
                              game=game or "algo"))
            try:
                await self._shoutout(user_id)
            except Exception as e:
                self.alerts.send("info", f"sin shoutout oficial para {args[0]} (Twitch exige directo y lo limita): {e}")

    # ---------- agradecimientos ----------

    def _announce(self, text: str) -> None:
        self.alerts.send("info", f"chat: {text}")
        self._chat(text)

    async def _shoutout(self, user_id: str) -> None:
        await self.twitch.shoutout(user_id)

    async def on_follow(self, user_id: str, login: str, name: str) -> None:
        self.chatlog.write({"t": "follow", "user_id": user_id, "login": login})
        self.thanks.on_follow(user_id, login, name)

    async def on_chat_event(self, ev: ChatEvent) -> None:
        self.chatlog.write({"t": "evento", **asdict(ev)})
        await self.thanks.on_event(ev)

    def _false_positive(self, row: FlagRow) -> dict:
        ex = {
            "id": f"fp-{row.id}", "categoria": NINGUNA, "texto": row.text, "autor": row.login,
            "contexto": row.context.get("canal", []), "previos": row.context.get("autor", []),
            "responde_a": row.context.get("responde_a"), "juego": row.context.get("juego") or None,
            "nota": f"falso positivo: el bot dijo {row.category}", "fuente": row.message_id,
        }
        return anonymize_example(ex, streamer=self.cfg.twitch.channel)

    async def undo(self, login: str, say) -> None:
        inc = self.store.last_incident(login)
        if not inc:
            say(f"no hay acciones de borrado recientes sobre @{login}")
            return
        self.store.revoke_incident(inc.strike_id)
        timed_out = not inc.shadow and any(r.timeout_s for r in inc.rows)
        if timed_out:
            try:
                await self.twitch.untimeout(inc.user_id)
            except Exception as e:  # puede que el timeout ya haya terminado
                log.info("unban de %s: %s", login, e)
        path = self.base / self.cfg.bot.false_positives_file
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            for row in inc.rows:
                f.write(json.dumps(self._false_positive(row), ensure_ascii=False) + "\n")
        extra = ", timeout retirado" if timed_out else ""
        n = f" ({len(inc.rows)} mensajes)" if len(inc.rows) > 1 else ""
        say(f"deshecho: strike de @{login} retirado{extra}{n}. Guardado como falso positivo para mejorar el bot.")
