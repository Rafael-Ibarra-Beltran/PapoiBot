<div align="center">
  <img src="assets/papoibot-logo.png" alt="Logo de PapoiBot" width="180">
  <h1>PapoiBot</h1>
  <p>
    <strong>Bot para el chat de Twitch que funciona con un modelo de lenguaje local.</strong><br>
    Modera el chat con contexto, gestiona la categoría y el título del stream, agradece el apoyo de la comunidad y responde comandos.
  </p>
  <p>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white" alt="Python 3.13+"></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/licencia-MIT-green.svg" alt="Licencia MIT"></a>
    <a href="https://github.com/ggml-org/llama.cpp"><img src="https://img.shields.io/badge/LLM-llama.cpp-000000" alt="llama.cpp"></a>
    <a href="https://dev.twitch.tv/docs/eventsub/"><img src="https://img.shields.io/badge/Twitch-EventSub-9146FF?logo=twitch&logoColor=white" alt="Twitch EventSub"></a>
    <img src="https://img.shields.io/badge/plataforma-Linux-FCC624?logo=linux&logoColor=black" alt="Plataforma: Linux">
  </p>
</div>

> [!NOTE]
> **Proyecto personal.** PapoiBot es un proyecto personal, desarrollado para uso personal en mi canal de Twitch. Está ajustado a mi canal, a mi PC y a mi forma de hacer directos. No es un producto ni un servicio, y se comparte tal cual, sin soporte. Si te sirve como referencia para tu propio bot, adelante.

## Contenido

- [Acerca del proyecto](#acerca-del-proyecto)
- [Características](#características)
- [Demo](#demo)
- [Cómo funciona](#cómo-funciona)
- [Stack tecnológico](#stack-tecnológico)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Uso](#uso)
- [Comandos](#comandos)
- [Configuración](#configuración)
- [Calidad y evaluación](#calidad-y-evaluación)
- [Privacidad y seguridad](#privacidad-y-seguridad)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Hoja de ruta](#hoja-de-ruta)
- [Licencia](#licencia)

## Acerca del proyecto

PapoiBot es un bot para el chat de Twitch que corre por completo en tu PC. Su función principal es la moderación: lee cada mensaje junto con su contexto (el chat reciente, los mensajes anteriores del autor, el mensaje al que responde y el juego del stream) y lo clasifica con un modelo de lenguaje local servido por `llama-server`. Borra insultos, odio, contenido sexual, amenazas y spam, y deja pasar la crítica, la violencia dentro del juego y las groserías usadas como exclamación.

Los mensajes se clasifican en tu propia GPU: no se envían a ningún servicio de IA externo y no hay costes por uso.

Además de moderar, PapoiBot cubre las tareas habituales de un bot de canal:

- **Gestión del stream**: cambia la categoría según el juego abierto en el PC o la escena activa de OBS, y cambia el título desde el chat, escrito a mano o propuesto por el modelo con el estilo de tus títulos anteriores.
- **Comunidad**: agradece follows, raids, subs, regalos y bits, y responde comandos públicos como `!followage`, `!uptime` o `!so`, al estilo de Nightbot o StreamElements.

## Características

### Moderación

- **Moderación con contexto**: el modelo ve de 15 a 22 líneas de chat, los mensajes anteriores del autor, la respuesta a la que contesta, el juego y el título del stream.
- **Modelo local y rápido**: Gemma 4 E4B (GGUF, 4 bits) sobre `llama-server`, con unos 3 GB de VRAM. En una RTX 5060 Ti tarda una mediana de 39 ms por mensaje.
- **Política editable** en [`policy.yaml`](policy.yaml): categorías, ejemplos, umbrales, timeouts y palabras del juego que no deben confundirse con violencia. Se recarga sin reiniciar el bot.
- **Anti-evasión**: entiende leetspeak, letras cirílicas o griegas, separadores, letras repetidas, caracteres invisibles, texto "zalgo" y mensajes partidos en varios.
- **Emotes de terceros**: reconoce los emotes de 7TV, BTTV y FrankerFaceZ, tanto globales como del canal, y no los confunde con texto ofensivo.
- **Strikes escalonados**: el primer strike solo borra, el segundo da 1 min de timeout, el tercero 10 min y a partir del cuarto 1 h. Caducan a las 24 h, y una ráfaga de mensajes en 30 s cuenta como un solo strike.
- **Detección de oleadas**: en raids y copypastas reutiliza el veredicto sin volver a llamar al modelo.
- **Integración con AutoMod**: rechaza o aprueba los mensajes que AutoMod retiene cuando la decisión está clara.
- **Lista de confianza**: a los mods, al broadcaster, a los VIPs y a los usuarios de confianza nunca se les borra nada; solo se avisa. Los VIP que dio el [VIP automático](#vip-automático-vip) se moderan como cualquiera.
- **Modo sombra**: registra lo que haría sin borrar nada, para probarlo antes de activarlo.
- **Fallo abierto**: si el modelo se cae o se atrasa, el chat sigue funcionando y los mods reciben un aviso.

### Gestión del stream

- **Categoría automática**: pone la categoría según la escena de OBS o el juego abierto en el PC (Steam y Proton sin configurar nada) y vuelve a Just Chatting al cerrarlo. Respeta los cambios hechos a mano.
- **Título del stream**: `!papoi titulo` lo cambia a mano o pide al modelo local una propuesta con el estilo de tus títulos anteriores, que solo se aplica si un mod la confirma.

### Comunidad

- **Agradecimientos en el chat**: follows (agrupados, una sola vez por persona y sin caer en oleadas de follow-bots), raids con shoutout oficial, subs, resubs, regalos y bits. Solo en directo y con plantillas editables.
- **Comandos para todo el chat**: `!followage`, `!uptime`, `!title`, `!category`, `!nickname` y `!so`.
- **Comandos de texto propios**, definidos en `comandos.yaml` o creados desde el chat con `!papoi cmd`, con variables como `{user}` o `{game}`.
- **Peticiones de canciones**: `!sr` añade a la cola de tu Spotify una búsqueda o un link de Spotify o YouTube, con espera y límite por persona. Los mods controlan la música con `!skip`, `!pause`, `!play` y `!volumen`.
- **Respuestas con el modelo local**: si alguien etiqueta al bot o responde a un mensaje suyo, contesta con el tono que elijas y el chat reciente como contexto. Solo a mensajes que pasan la moderación, y su propia respuesta también pasa por el clasificador.
- **VIP automático**: da VIP a quien viene seguido a los directos (por defecto, 5 de los últimos 6) y se lo quita si deja de venir. Nunca toca los VIP que pones a mano, y tiene un modo de prueba que solo avisa de lo que haría.

### Operación

- **Comandos para mods** (`!papoi`): estado, estadísticas, deshacer, perdonar, lista de confianza, recarga en caliente, categoría, título y VIP automático.
- **Métricas de latencia**: tiempos p50 y p95 por etapa, desde que Twitch entrega el mensaje hasta que se borra.
- **Avisos** en la terminal y, de forma opcional, en un canal de Discord por webhook.
- **Mejora continua**: registra el chat, permite etiquetar casos reales anonimizados y evalúa cada cambio contra un banco de pruebas.

## Demo

![Sesión de ejemplo de PapoiBot en la terminal](docs/demo.svg)

<sub>Sesión de ejemplo con los mismos formatos que imprime el bot. Los usuarios y los tiempos son ilustrativos.</sub>

Lo que el bot escribe en el chat (con `chat = true`):

```text
papoibot: PapoiBot activo
papoibot: @viewer3, borré tu mensaje (sexual). Strike 1.
papoibot: @viewer8, borré tu mensaje (amenaza). Strike 2, timeout 1 min.
papoibot: PapoiBot: @viewer4 es de confianza: solo aviso, nunca borro sus mensajes
papoibot: PapoiBot: revisión automática en pausa, los mods siguen aquí
papoibot: 🎮 Categoría: PEAK
```

## Cómo funciona

### Moderación del chat

```mermaid
flowchart TD
    A["Chat de Twitch<br/>(EventSub)"] --> B["Emotes 7TV, BTTV y FFZ<br/>fuera del texto"]
    B --> C["Normalización<br/>anti-evasión"]
    C --> D["Contexto<br/>chat, autor, respuesta y juego"]
    D --> E{"¿Oleada<br/>conocida?"}
    E -->|"no"| F["Clasificador local<br/>(llama-server)"]
    F --> G{"Confianza de<br/>infracción"}
    E -->|"sí"| G
    G -->|"0.85 o más"| H["Borrar + strike<br/>(+ timeout)"]
    G -->|"entre 0.50 y 0.85"| I["Aviso a los mods"]
    G -->|"menos de 0.50"| J["El mensaje pasa"]
```

1. **Entrada**: los mensajes llegan por EventSub y pasan al bucle principal al instante.
2. **Emotes** (`emotes.py`): se quitan los emotes de 7TV, BTTV y FFZ. Las listas se descargan al arrancar y cada 30 min. Un mensaje que solo contiene palabras con forma de emote de otro canal (`sinsonyaPOTTY`) se juzga sin los mensajes previos del autor.
3. **Normalización anti-evasión** (`normalize.py`): convierte leetspeak, homoglifos, separadores, letras repetidas, caracteres invisibles y zalgo, y junta los mensajes partidos del mismo autor.
4. **Contexto** (`context.py`): se toma al procesar el mensaje, no al recibirlo, y sin los mensajes ya borrados. Los mensajes de un mismo autor se procesan en orden, así que un insulto ya borrado no contagia a los siguientes.
5. **Clasificador** (`classifier.py`): el modelo responde una sola etiqueta de `policy.yaml`. La confianza de infracción sale de las probabilidades del primer token: `1 - P(ninguna)`.
6. **Oleadas** (`waves.py`): si 3 o más cuentas mandan el mismo texto en 30 s, se reutiliza el veredicto y se avisa a los mods una sola vez.
7. **Decisión** (`decide.py`):
   - Con una confianza de 0.85 o más, se borra el mensaje y se suma un strike, pero solo si Twitch confirma el borrado.
   - Con una confianza entre 0.50 y 0.85, o si la respuesta del modelo sale de formato, solo se avisa a los mods.
   - A los mods, al broadcaster, a los VIPs y a los usuarios de la lista de confianza nunca se les borra nada: solo se avisa.
8. **AutoMod**: los mensajes que AutoMod retiene todavía no los ve nadie, y PapoiBot los revisa:
   - si la infracción es clara (0.85 o más), los rechaza sin sumar strike;
   - si es claro que son inocentes (0.90 o más), los aprueba;
   - el resto, y lo retenido por un término bloqueado del canal, lo decide un mod.
9. **Fallo abierto**: si el modelo no responde o la cola se atrasa más de 3 s, los mensajes pasan sin revisar y se genera una alerta. AutoMod de Twitch sigue siendo la primera capa.

### Categoría automática

```mermaid
flowchart TD
    A{"¿La escena activa de OBS está<br/>en [categoria.escenas]?"} -->|"sí"| B["Categoría de la escena<br/>(al momento)"]
    A -->|"no"| C{"¿Juego abierto?<br/>(procesos cada 20 s)"}
    C -->|"Steam / Proton"| D["Nombre de la<br/>biblioteca de Steam"]
    C -->|"otro"| E["Tabla<br/>[categoria.juegos]"]
    C -->|"ninguno"| F["Just Chatting"]
    D --> G["Categoría de Twitch<br/>(búsqueda + caché)"]
    E --> G
    B --> H{"¿Fijada a mano?"}
    G --> H
    F --> H
    H -->|"no"| I["Cambiar en Twitch<br/>y avisar en el chat si hay directo"]
    H -->|"sí"| J["Se respeta hasta que<br/>cambie lo detectado"]
```

1. **Escena de OBS** (`obs.py`): si la escena activa está en `[categoria.escenas]`, manda sobre todo lo demás. El bot se entera al momento por obs-websocket. Al salir de ella a una escena que no está en la lista, vuelve al momento a la categoría del juego abierto.
2. **Juego abierto** (`games.py`): cada 20 s se miran los procesos del PC. Los juegos de Steam, nativos o con Proton, se reconocen solos por la carpeta de la biblioteca en la que están, y el nombre sale de su ficha de Steam. Proton y los runtimes de Steam no cuentan como juegos. Los demás juegos se reconocen por `[categoria.juegos]`. Con varios abiertos, gana el último que se abrió.
3. **Sin nada**: se usa `default` (Just Chatting).
4. **Esperas** (`category.py`): un juego cuenta tras 40 s abierto, y al cerrarlo se esperan 2 min antes de volver a Just Chatting. Así un crash o un reinicio no hacen saltar la categoría.
5. **Cambios a mano**: si cambias la categoría desde Twitch o con `!papoi categoria <nombre>`, el bot la respeta hasta que cambie el juego o la escena. Lo mismo con la que encuentre al arrancar si no hay ningún juego abierto ni escena de la lista; si los hay, pone la suya, porque la que había suele quedar del último stream. El bot reconoce sus propios cambios y no los confunde con los tuyos.
6. **Seguridad**: si Twitch no tiene la categoría de un juego, no se toca y sale un aviso. El modo sombra no la frena: solo afecta a la moderación.

### Título del stream

El título solo cambia por comando, nunca de forma automática:

1. **A mano**: `!papoi titulo <texto>` lo pone tal cual (Twitch admite hasta 140 caracteres).
2. **Generado** (`titles.py`): `!papoi titulo generar [idea]` le pide al mismo modelo local un título para el juego actual, imitando tus títulos anteriores: los 8 más recientes del canal y los ejemplos fijos de `[titulo]`. El bot guarda cada título que tiene el canal (lo lee cada 60 s) y, la primera vez, toma los de tus directos pasados. El modelo no repite un título que ya usaste y, si la respuesta no sirve, lo intenta otra vez.
3. **Confirmación**: la propuesta sale en el chat y solo se aplica con `!papoi titulo ok`, tuyo o de cualquier mod, durante 5 min.

El modelo atiende una sola petición a la vez: mientras escribe el título (alrededor de un segundo), la revisión del chat espera.

## Stack tecnológico

| Área | Tecnología |
|---|---|
| Lenguaje | Python 3.13, `asyncio` |
| Twitch | [twitchAPI](https://github.com/Teekeks/pyTwitchAPI): EventSub por WebSocket, API Helix y OAuth |
| Modelo | [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`) con [Gemma 4 E4B-it QAT](https://huggingface.co/unsloth/gemma-4-E4B-it-qat-GGUF) en GGUF |
| OBS | [simpleobsws](https://github.com/IRLToolkit/simpleobsws) sobre obs-websocket v5 |
| HTTP | [httpx](https://www.python-httpx.org/) |
| Configuración | TOML (`tomllib`), YAML ([PyYAML](https://pyyaml.org/)) y validación con [pydantic](https://docs.pydantic.dev/) |
| Persistencia | SQLite (strikes, acciones, lista de confianza, categorías, títulos, comandos y follows) y JSONL (registro del chat y banco de pruebas) |
| Terminal | [rich](https://github.com/Textualize/rich) |
| Integraciones | APIs públicas de 7TV, BTTV y FrankerFaceZ, webhooks de Discord, Web API de Spotify (PKCE) y oEmbed de YouTube |
| Herramientas | [uv](https://docs.astral.sh/uv/), pytest y pytest-asyncio |

## Requisitos

- GPU con unos 3 GB de VRAM libres y llama.cpp compilado para ella, con `llama-server` en el `PATH`. Probado con CUDA en una NVIDIA RTX 5060 Ti.
- Python 3.13 o superior y [uv](https://docs.astral.sh/uv/).
- Linux. Los scripts de `scripts/` usan Bash y la categoría automática lee los procesos de `/proc`.
- Una cuenta de Twitch para el bot, con rol de moderador en el canal, y una app registrada en la consola de desarrolladores de Twitch.
- Opcional, para las peticiones de canciones: Spotify Premium y una app en el panel de desarrolladores de Spotify.
- Opcional, para la categoría automática: acceso a la cuenta del canal (para autorizarla una vez), OBS Studio 28 o superior (ya trae obs-websocket) si quieres usar escenas, y Steam para que los juegos se reconozcan solos.

## Instalación

1. Clona el repositorio e instala las dependencias:

   ```bash
   git clone https://github.com/<usuario>/papoibot.git
   cd papoibot
   uv sync
   ```

2. Crea una cuenta de Twitch para el bot (por ejemplo, `papoibot`) y hazla moderadora del canal con `/mod papoibot`.
3. Crea una app en <https://dev.twitch.tv/console/apps>:
   - URL de redirección OAuth: `http://localhost:17563`
   - Categoría: Chat Bot
4. Copia los archivos de ejemplo:

   ```bash
   cp config.example.toml config.toml
   cp comandos.example.yaml comandos.yaml
   ```

   En `config.toml` rellena el `client_id` y el canal; en `comandos.yaml`, tus enlaces y nicks.
5. Crea un archivo `.env` junto a `config.toml` con los secretos (también valen como variables de entorno):

   ```dotenv
   TWITCH_CLIENT_SECRET=...
   # Solo si usas escenas de OBS:
   OBS_WEBSOCKET_PASSWORD=...
   ```

6. Activa AutoMod y la lista de términos bloqueados en el panel de creador. Esa capa retiene los mensajes antes de que se vean.
7. Descarga el modelo en `models/`:

   ```bash
   uvx --from huggingface_hub hf download unsloth/gemma-4-E4B-it-qat-GGUF gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf --local-dir models
   ```

### Autorización en Twitch

La primera vez que arranques, se abrirá el navegador para autorizar. **Inicia sesión con la cuenta del bot, no con la del canal.** El token se guarda en `.tokens.json`. Para la categoría automática, el título y el VIP automático hace falta además autorizar una vez la cuenta del canal con `uv run papoibot auth-canal` (ver [Categoría automática](#categoría-automática-categoria)).

| Cuenta | Permisos | Para qué |
|---|---|---|
| Bot (`.tokens.json`) | `user:read:chat`, `user:write:chat` | Leer el chat y escribir en él |
| | `moderator:manage:chat_messages`, `moderator:manage:banned_users` | Borrar mensajes, dar y quitar timeouts |
| | `moderator:manage:automod` | Revisar los mensajes que retiene AutoMod |
| | `moderator:read:followers`, `moderator:manage:shoutouts` | Agradecer follows, `!followage`, shoutouts y `!so` |
| Canal (`.tokens-canal.json`) | `channel:manage:broadcast` | Cambiar la categoría y el título |
| | `channel:read:vips`, `channel:manage:vips` | Dar y quitar VIP (solo si `[vip]` está activado al ejecutar `auth-canal`) |
| Spotify (`.tokens-spotify.json`) | `user-read-playback-state`, `user-modify-playback-state` | Ver la cola y lo que suena, añadir canciones y controlar la reproducción |

Cuando el bot necesita un permiso nuevo, vuelve a abrir el navegador una vez. Si tu navegador tiene abierta la sesión del canal, autoriza desde una **ventana privada** o desde un perfil con la sesión del bot. Si autorizas por error con la cuenta del canal, el bot se detiene y te pide borrar `.tokens.json`.

## Uso

```bash
scripts/run.sh
```

El script arranca `llama-server` si no está en marcha y después el bot. Ctrl+C detiene ambos. Por defecto el bot arranca en **modo sombra**: registra lo que haría, pero no borra nada.

**Para quitar el modo sombra:** haz 2 streams en sombra y etiqueta sus borrados (ver [Registro del chat y etiquetado](#registro-del-chat-y-etiquetado)). Si ninguno fue injusto, pon `shadow = false`.

### Mensajes en el chat

Con `chat = true` en `[bot]` (el valor por defecto), el bot escribe en el chat:

- las respuestas a `!papoi` y a los [comandos para todo el chat](#comandos-para-todo-el-chat);
- un aviso al borrar fuera del modo sombra: «@usuario, borré tu mensaje (categoría). Strike N». Manda como mucho un aviso por usuario cada minuto y 5 avisos cada 30 s, y ninguno por los mensajes de una oleada, para no inundar el chat en una raid;
- «PapoiBot activo» al arrancar, y un aviso si el modelo se cae o vuelve;
- «🎮 Categoría: …» cuando la categoría automática la cambia, solo en directo;
- los agradecimientos por follows, raids, subs, regalos y bits (ver [Agradecimientos](#agradecimientos-eventos));
- las respuestas a quien lo etiqueta, si están activadas (ver [Respuestas](#respuestas-respuestas)).

Con `chat = false`, todo sale solo en la terminal y en Discord.

### Retraso del chat (opcional)

Twitch puede retrasar 2 s el chat para quien no es mod. Si el bot recibe los mensajes antes que los viewers, un mensaje borrado a tiempo nunca llega a verse. La documentación de Twitch no lo confirma, así que hay que comprobarlo:

1. Fuera de directo y con `shadow = false`, activa en el panel de creador el retraso de chat de 2 s.
2. Con una cuenta que no sea mod, manda 10 insultos claros. Con otra cuenta que tampoco sea mod, desde otro navegador o una ventana privada, mira el chat.
3. Déjalo activado si la segunda cuenta no ve ninguno de los insultos y el total p95 de `!papoi status` es menor de 1,5 s. Si no, desactívalo.

## Comandos

### Comandos para todo el chat

Cualquiera los puede usar. Cada comando espera `cooldown_s` (10 s) antes de responder otra vez; los mods no esperan. El mensaje se modera igual que cualquier otro y el bot solo contesta si pasa la moderación: `!abrazo <insulto>` se borra y no se responde, así que el bot nunca repite en el chat un texto que se iba a borrar. Si el bot no pudo revisar el mensaje (fallo abierto), solo contesta los comandos cuya respuesta no copia lo que escribió el usuario: `!abrazo <texto>` no se responde, pero `!discord` o `!uptime` sí. Los comandos de los mods se responden al momento.

| Comando | Qué hace |
|---|---|
| `!comandos` | Lista de comandos disponibles |
| `!followage [@usuario]` / `!follow` | Desde cuándo sigue al canal: «pepe sigue a tu_canal desde hace 1 año y 3 meses (06/09/2025)» |
| `!uptime` | Cuánto lleva el directo, o que no está en directo |
| `!title` / `!titulo` / `!título` | Muestra el título. Un mod con texto lo cambia, como `!papoi titulo <texto>` (también `!title generar` y `!title ok`) |
| `!category` / `!categoria` / `!categoría` / `!game` / `!juego` | Muestra la categoría. Un mod con un nombre la cambia, como `!papoi categoria <nombre>` |
| `!nickname [juego]` / `!nick` | Tu nick en el juego de la categoría actual, o en el que se pida (`!nick mc`). Sin nick para ese juego, la lista de todos. Se configuran en `comandos.yaml` |
| `!so @canal` | **Solo mods.** Mensaje para seguir a ese canal con su última categoría y shoutout oficial de Twitch (solo en directo; Twitch permite 1 cada 2 min y 1 por canal cada hora) |
| `!sr <canción o link>` / `!songrequest` | Añade una canción a la cola de Spotify: búsqueda por nombre, link de una canción de Spotify o link de YouTube (ver [Peticiones de canciones](#peticiones-de-canciones-spotify)). Un mod con `!sr off` / `!sr on` cierra o abre las peticiones |
| `!cancion` / `!canción` / `!song` | Lo que suena en Spotify, quién lo pidió y su link |
| `!cola` / `!queue` | Las 5 siguientes canciones y quién las pidió |
| `!skip`, `!prev`, `!pause` / `!pausa`, `!play` | **Solo mods.** Siguiente canción, anterior, pausa y reanudar |
| `!volumen <0-100>` / `!vol` | **Solo mods.** Volumen de Spotify |
| `!discord`, `!redes`, `!lurk`… | Comandos de texto de `comandos.yaml` o creados con `!papoi cmd` |

### Comandos de mods (`!papoi`)

**Solo el broadcaster y los mods** pueden usarlos. Si los escribe cualquier otra persona, incluidos los VIPs y la lista de confianza, se tratan como un mensaje normal. Las respuestas salen en la terminal, en Discord y en el chat. `!papoi` sin nada más equivale a `!papoi status`, y un comando que no existe (o al que le falta el usuario) responde con la lista de comandos.

#### Estado

| Comando | Qué hace |
|---|---|
| `!papoi` / `!papoi status` | Modo sombra sí o no, estado del modelo, mensajes en cola, latencias p50/p95 de la decisión y del borrado completo, y acciones desde el inicio. El detalle por etapa (Twitch → bot, cola, modelo, borrado) va a la terminal y a Discord |
| `!papoi stats` | Desde el arranque: mensajes vistos, revisados y sin revisar, borrados (reales y en sombra), avisos, mensajes en oleadas y mensajes de AutoMod aprobados y rechazados |
| `!papoi help` | Lista de comandos |

#### Moderación y confianza

| Comando | Qué hace |
|---|---|
| `!papoi shadow on` / `off` | Activa o desactiva el modo sombra sin reiniciar. En sombra el bot registra lo que haría, pero no borra ni da timeouts. La categoría y el título funcionan igual |
| `!papoi undo <usuario>` | Deshace su último strike, con todos los mensajes de la ráfaga, y le quita el timeout. Guarda los mensajes como falso positivo en `eval/falsos_positivos.jsonl` |
| `!papoi perdonar <usuario>` | Retira todos sus strikes vigentes y el timeout, sin guardarlo como falso positivo |
| `!papoi strikes <usuario>` | Cuántos strikes vigentes tiene, en modo real y en sombra, y a las cuántas horas caducan |
| `!papoi confiar <usuario>` | Lo añade a la lista de confianza: sus mensajes solo generan avisos y nunca se borran |
| `!papoi desconfiar <usuario>` | Lo quita de la lista de confianza |
| `!papoi reload` | Recarga `policy.yaml`, `comandos.yaml` y las listas de emotes sin reiniciar. Si la política o los comandos tienen un error, avisa y sigue con lo anterior |

#### Comandos de texto

Se guardan en la base de datos y mandan sobre los de `comandos.yaml` con el mismo nombre. El texto se guarda tal cual, con emotes y `@`, y admite las mismas variables que `comandos.yaml`.

| Comando | Qué hace |
|---|---|
| `!papoi cmd add !nombre <texto>` | Crea un comando: `!papoi cmd add !hola Hola {user}, bienvenido`. No puede pisar uno integrado ni uno que ya exista |
| `!papoi cmd edit !nombre <texto>` | Cambia un comando. Si es de `comandos.yaml`, lo sobrescribe desde el chat |
| `!papoi cmd del !nombre` | Borra un comando creado desde el chat (los de `comandos.yaml` se borran en el archivo) |
| `!papoi cmd list` | Comandos creados desde el chat y los de `comandos.yaml` |

#### Categoría y título del stream

Los de categoría necesitan la [categoría automática](#categoría-automática-categoria) activada, y los de título, el token de la cuenta del canal (`uv run papoibot auth-canal`). También valen con tilde: `!papoi categoría` y `!papoi título`.

| Comando | Qué hace |
|---|---|
| `!papoi categoria` | Estado: si es automática o está fija a mano, el juego detectado, la escena de OBS, la categoría que tocaría y la que hay en Twitch |
| `!papoi categoria <nombre>` | Pone esa categoría (nombre exacto de Twitch o, si no hay, el primer resultado de la búsqueda) y la deja fija hasta que cambie el juego o la escena |
| `!papoi categoria auto` | Quita la categoría fija y vuelve al automático al momento |
| `!papoi titulo` | Muestra el título actual y la propuesta pendiente, si hay una |
| `!papoi titulo <texto>` | Pone ese título tal cual, con sus `@`, emojis y espacios (máximo 140 caracteres) |
| `!papoi titulo generar [idea]` | El modelo local propone un título para el juego actual con el estilo de tus títulos anteriores. La idea es opcional: `!papoi titulo generar speedrun con amigos`. Otro `generar` da una propuesta nueva |
| `!papoi titulo ok` | Aplica la propuesta pendiente. Vale para ti o para cualquier mod, durante 5 min |

#### VIP automático

Necesitan `[vip]` activado (ver [VIP automático](#vip-automático-vip)).

| Comando | Qué hace |
|---|---|
| `!papoi vip` | Modo (prueba o de verdad), cuántos VIP dio el bot, directos registrados y quién cumple ahora la regla sin tener VIP |
| `!papoi vip <usuario>` | A cuántos de los últimos directos vino y si tiene VIP del bot o está excluido |
| `!papoi vip excluir <usuario>` | Nunca recibe VIP automático y deja de registrarse su asistencia. Si tenía VIP del bot, se le quita |
| `!papoi vip incluir <usuario>` | Deshace la exclusión |
| `!papoi vip olvidar <usuario>` | Borra sus datos de asistencia (por ejemplo, si lo pide). Si tenía VIP del bot, se le quita |

### Comandos de terminal

| Comando | Qué hace |
|---|---|
| `scripts/run.sh` | Arranca `llama-server` si no está en marcha y después el bot. Ctrl+C detiene los dos. Los argumentos pasan a `papoibot` |
| `scripts/serve.sh [modelo.gguf]` | Arranca solo `llama-server` en la GPU. Variables: `PAPOI_MODEL`, `PAPOI_LLAMA_PORT` (8091), `PAPOI_PARALLEL` (igual a `workers`) y `PAPOI_LLAMA_EXTRA` |
| `uv run papoibot [--config ruta]` | Arranca solo el bot, con `llama-server` ya en marcha. Por defecto lee `config.toml` |
| `uv run papoibot auth-canal` | Autoriza una vez la cuenta del canal para cambiar la categoría y el título y, con `[vip]` activado, dar y quitar VIP. Guarda el token en `.tokens-canal.json` |
| `uv run papoibot auth-spotify` | Conecta tu cuenta de Spotify para `!sr` y los controles de música. Guarda el token en `.tokens-spotify.json` |
| `uv run python scripts/etiquetar.py [logs...]` | Etiqueta casos reales del registro del chat (ver [Registro del chat y etiquetado](#registro-del-chat-y-etiquetado)) |
| `uv run python eval/run_eval.py ...` | Evaluación de calidad y rendimiento (ver [Banco de pruebas](#banco-de-pruebas)) |
| `uv run pytest` | Pruebas unitarias |

## Configuración

PapoiBot se configura con tres archivos: `config.toml` (conexión y comportamiento), `policy.yaml` (qué se modera) y `comandos.yaml` (comandos de texto y nicks). Los secretos van en `.env`.

### `config.toml`

Parte de [`config.example.toml`](config.example.toml), que documenta todas las opciones. Las principales de `[bot]`:

| Opción | Por defecto | Descripción |
|---|---|---|
| `shadow` | `true` | Modo sombra: registra sin borrar |
| `chat` | `true` | El bot escribe en el chat |
| `automod` | `true` | Revisar los mensajes que retiene AutoMod |
| `discord_webhook` | `""` | Webhook opcional de un canal privado de mods |
| `workers` | `1` | Peticiones simultáneas al modelo; debe coincidir con `PAPOI_PARALLEL` de `scripts/serve.sh` |
| `channel_context` | `15` | Líneas de chat que ve el modelo como mínimo |
| `channel_context_extra` | `7` | Líneas extra del contexto por bloques (`0` = ventana fija) |
| `author_window_s` | `30` | Ventana para juntar los mensajes del mismo autor |
| `author_context` | `5` | Máximo de mensajes previos del autor |
| `max_queue_age_s` | `3.0` | Los mensajes que esperan más pasan sin revisar (fallo abierto) |
| `retention_days` | `30` | Días que se conservan el registro del chat y la base de datos |

### Categoría automática (`[categoria]`)

Para activarla:

1. Ejecuta `uv run papoibot auth-canal` e inicia sesión con la **cuenta del canal**, no la del bot. Si el navegador tiene abierta la del bot, cierra sesión o usa otro perfil. Twitch solo deja cambiar la categoría y el título con un token del canal. Se guarda en `.tokens-canal.json`, solo con el permiso `channel:manage:broadcast`. Si falta o caduca, el bot arranca igual, sin categoría automática ni cambios de título, y avisa.
2. Si usas escenas: en OBS, *Herramientas → Ajustes del servidor WebSocket*, activa el servidor y copia la contraseña a `.env` como `OBS_WEBSOCKET_PASSWORD`. Si OBS no está abierto, el bot sigue solo con los procesos y reconecta solo.
3. En `config.toml`, pon `enabled = true` en `[categoria]`.

| Opción | Por defecto | Descripción |
|---|---|---|
| `enabled` | `false` | Activa la categoría automática |
| `default` | `"Just Chatting"` | Categoría sin juego abierto ni escena de la lista |
| `poll_s` | `20` | Cada cuántos segundos se miran los procesos |
| `enter_s` | `40` | Segundos seguidos que un juego tiene que estar abierto para contar |
| `exit_s` | `120` | Segundos de espera tras cerrar el juego antes de volver a `default` |
| `chat_template` | `"🎮 Categoría: {categoria}"` | Aviso en el chat al cambiarla, solo en directo (`""` = sin aviso) |
| `ignorar` | `[]` | AppIDs de Steam o texto de procesos que no son juegos |
| `obs_url` | `"ws://127.0.0.1:4455"` | Servidor WebSocket de OBS. La contraseña va en `.env` |
| `token_file` | `".tokens-canal.json"` | Token de la cuenta del canal (categoría y título) |
| `[categoria.escenas]` | vacía | Escena de OBS → categoría. Manda sobre el juego abierto. Sin escenas, OBS no se usa |
| `[categoria.juegos]` | vacía | Juegos sin Steam: texto de la línea de comandos del proceso → categoría |
| `[categoria.renombrar]` | vacía | Juegos de Steam cuyo nombre no coincide con la categoría de Twitch |

```toml
[categoria.escenas]
"Minecraft" = "Minecraft"
"PEAK" = "PEAK"
"The Seven Deadly Sins" = "The Seven Deadly Sins: Origin"

[categoria.juegos]
".minecraft" = "Minecraft"

[categoria.renombrar]
"Final Fantasy IV (3D Remake)" = "Final Fantasy IV"
```

Usa el nombre **exacto** de la categoría de Twitch. Si no coincide, el bot usa el primer resultado de la búsqueda de Twitch y lo anota en la terminal. Por ejemplo, "The Seven Deadly Sins" a secas da *Knights of Britannia*, no *Origin*. Las categorías encontradas se guardan en la base de datos; si una sale mal, corrígela con el nombre exacto.

### Título (`[titulo]`)

| Opción | Por defecto | Descripción |
|---|---|---|
| `ejemplos` | `[]` | Títulos que el modelo imita al generar uno, además de los 8 más recientes del canal |

```toml
[titulo]
ejemplos = ["PEAK con amigos 🧗 | si me caigo es culpa del lag", "Origin hasta que el gacha me quiera ✨"]
```

El historial de títulos se guarda solo en la base de datos (los 20 últimos). Los ejemplos sirven para fijar un estilo aunque cambies de títulos.

### Agradecimientos (`[eventos]`)

Todo va con el token del bot (no hace falta `auth-canal`): follows por `channel.follow`, y subs, regalos y raids por `channel.chat.notification`. Los bits llegan en el propio mensaje. En los regalos masivos se agradece una vez el regalo, no cada sub, y se ignoran los avisos de otros canales en un chat compartido.

| Opción | Por defecto | Descripción |
|---|---|---|
| `enabled` | `true` | Activa los agradecimientos |
| `solo_en_directo` | `true` | Fuera de directo no se agradece nada |
| `follow` | `"¡Gracias por el follow, {users}! 💜"` | Un mensaje por ventana con todos los nombres |
| `follow_ventana_s` | `15` | Segundos en los que se juntan los follows |
| `follow_max_nombres` | `5` | Con más: «A, B, C, D, E y 3 más» |
| `follow_oleada` | `10` | Más follows que estos en una ventana no se agradecen: se avisa a los mods de una posible oleada de follow-bots |
| `raid` | `"¡{user} llegó con una raid de {viewers}! …"` | También `{login}` |
| `raid_shoutout` | `true` | Shoutout oficial de Twitch al canal que hizo la raid |
| `sub` / `resub` | … | `{user}`; en `resub`, `{months}` (meses acumulados) |
| `regalo` / `regalo_masivo` | … | `{user}` (o «Anónimo»), `{recipient}` en `regalo`; `{subs}` («1 sub», «5 subs») y `{count}` en `regalo_masivo` |
| `bits` / `bits_minimo` | … / `1` | `{user}` y `{bits}` |
| `nombres_prohibidos` | `[]` | Trozos de nombre que el bot nunca repite en el chat (se comparan sin acentos, leet ni separadores) |

Una plantilla vacía (`""`) desactiva ese agradecimiento. Cada follow se agradece una sola vez, aunque la persona deje de seguir y vuelva.

### Comandos públicos (`[comandos]` y `comandos.yaml`)

| Opción | Por defecto | Descripción |
|---|---|---|
| `archivo` | `"comandos.yaml"` | Comandos de texto y nicks. Parte de [`comandos.example.yaml`](comandos.example.yaml) |
| `cooldown_s` | `10` | Espera de cada comando entre usos (los mods no esperan) |
| `so` | `"¡Vayan a seguir a {user}! twitch.tv/{login} — …{game}"` | Mensaje de `!so` |

```yaml
comandos:
  discord:
    respuesta: "Únete al Discord: https://discord.gg/..."
  abrazo:
    respuesta: "{user} le da un abrazo a {touser} 🤗"
    alias: [hug]
    cooldown_s: 30
  reglas:
    respuesta: "Respeta a todos"
    solo_mods: true

nicknames:
  - juego: Minecraft      # nombre exacto de la categoría en Twitch
    alias: [mc]
    nick: TuNick
```

Variables: `{user}` (quien lo usa), `{touser}` (lo primero que escribe después, sin `@`, o quien lo usa), `{args}` (todo lo que escribe después), `{game}` y `{title}`. Los nombres de los comandos integrados no se pueden usar. Después de editarlo, `!papoi reload`.

### Peticiones de canciones (`[spotify]`)

`!sr` añade canciones a la cola de **tu** Spotify, en el dispositivo donde lo tengas abierto. Hace falta Spotify Premium y que esté abierto y reproduciendo.

1. Crea una app en el [panel de desarrolladores de Spotify](https://developer.spotify.com/dashboard). Marca **Web API** y añade la URL de redirección `http://127.0.0.1:8888/callback` tal cual: Spotify no acepta `localhost`.
2. Copia su **Client ID** en `client_id` de `[spotify]`. No hace falta el secreto: la autorización usa PKCE.
3. Ejecuta `uv run papoibot auth-spotify` e inicia sesión con tu cuenta de Spotify. Si algún día Spotify deja de aceptar el permiso, el bot avisa y basta con repetir este paso.
4. Pon `enabled = true` y arranca el bot.

| Opción | Por defecto | Descripción |
|---|---|---|
| `client_id` | `""` | Client ID de la app de Spotify |
| `puerto` | `8888` | Puerto de la URL de redirección (debe coincidir con el de la app) |
| `solo_en_directo` | `true` | Fuera de directo solo los mods pueden pedir canciones |
| `cooldown_s` | `60` | Espera de cada persona entre peticiones (los mods no esperan) |
| `max_por_usuario` | `2` | Canciones de una persona esperando en la cola a la vez (`0` = sin límite) |
| `duracion_max_s` | `600` | No se aceptan canciones más largas (`0` = sin límite) |
| `explicitas` | `false` | `true` acepta las canciones marcadas como explícitas |

- **Qué acepta `!sr`**: texto (busca en Spotify y añade el primer resultado), un link de una canción de Spotify, o un link de YouTube (`youtube.com`, `youtu.be`, Shorts o YouTube Music). Del video se lee el título, se le quita lo que sobra («Official Video», «Lyrics»…) y se busca en Spotify; lo que no está en Spotify no se puede poner. Los links de álbumes, playlists y otras webs se rechazan.
- **Moderación**: `!sr` pasa por la moderación como cualquier mensaje, y si el bot no pudo revisarlo (fallo abierto) no se atiende. La excepción es un `!sr` que solo trae un enlace de canción: no hay texto que juzgar, y el modelo confundía con spam los parámetros de rastreo de YouTube (`?pp=…`).
- **Límites**: los mods se saltan la espera, el límite por persona y los filtros. Una canción que ya suena o que ya está en la cola no se repite.
- **Lo que Spotify no permite**: quitar canciones de la cola. Si alguien pide una que no debía, un mod la salta con `!skip` cuando le toque. `!cola` enseña también lo que viene de la playlist o del autoplay.

### Respuestas (`[respuestas]`)

Con `enabled = true`, el bot contesta cuando alguien escribe `@cuenta_del_bot` o responde a un mensaje suyo. Genera la respuesta con el mismo modelo local que modera, con el juego, el título y las últimas líneas del chat como contexto, y la manda como «@usuario …».

| Opción | Por defecto | Descripción |
|---|---|---|
| `solo_en_directo` | `true` | Fuera de directo solo contesta a los mods y al broadcaster |
| `personalidad` | `"bromista y amable"` | Quién es y cómo habla; entra tal cual en el prompt |
| `ejemplos` | `[]` | Mensajes de muestra con el estilo que quieres. Con un modelo pequeño fijan el tono mucho mejor que describirlo |
| `cooldown_s` | `5` | Espera entre dos respuestas cualesquiera (los mods no esperan) |
| `cooldown_usuario_s` | `30` | Espera de cada persona entre respuestas (los mods no esperan) |
| `max_tokens` | `80` | Tope de cada respuesta |

- **Moderación primero**: solo contesta si el mensaje que lo etiqueta se revisó y no se marcó. La respuesta pasa también por el clasificador y por `nombres_prohibidos`; si sale marcada, o lleva un enlace, no se envía. Así nadie consigue que el bot diga un insulto pidiéndoselo.
- **Contra abusos**: no hace tareas, textos largos, código, listas ni cálculos complicados, y no repite palabras ni hace spam aunque se lo pidan; contesta con una negativa en broma. Si el mensaje pide algo así («escribe 20 veces…», «redáctame…», una cuenta con muchos números), el prompt lleva además un aviso explícito. Una respuesta que repite una palabra 4 veces o lo mismo que el bot acaba de decir se descarta y se pide otra; si la segunda tampoco sirve, no contesta.
- **Sin frenar la moderación**: el modelo atiende una petición a la vez y una respuesta lo ocupa unos 0,3-0,9 s (medido con la GPU libre; con un juego abierto puede tardar más). Si hay mensajes esperando revisión, la respuesta espera como mucho 2 s y, si no, no se da. Un fallo al responder se descarta en silencio: no cuenta como caída del modelo.
- **Sin memoria**: usa solo el chat reciente que el bot ya tiene en memoria para moderar, más sus propios mensajes recientes para seguir el hilo. No guarda nada nuevo de nadie.

### VIP automático (`[vip]`)

Con `enabled = true`, el bot lleva la cuenta de quién viene a cada directo y gestiona el VIP solo. Un directo cuenta para alguien si escribe 3 mensajes en él (los de solo emotes también valen). Se cuenta por directos, no por días: si un mes no haces stream, nadie pierde la racha.

| Opción | Por defecto | Descripción |
|---|---|---|
| `modo` | `"sombra"` | `sombra`: solo avisa en la terminal y en Discord de a quién daría VIP (y de a quién se lo quitaría, si ya hay VIP dados por el bot). `auto`: lo hace de verdad |
| `mensajes` | `3` | Mensajes en un directo para que cuente como asistencia |
| `dar_con` / `dar_de` | `5` / `6` | Recibe VIP quien vino a 5 de los últimos 6 directos. Faltar a uno no reinicia la cuenta |
| `quitar_con` / `quitar_de` | `1` / `8` | Pierde el VIP que le dio el bot quien vino a 1 o menos de los últimos 8. Con un margen distinto al de dar, nadie entra y sale cada semana |
| `duracion_min` | `45` | Minutos. Un directo más corto no cuenta ni a favor ni en contra |
| `pausa_max` | `30` | Minutos. Si el directo se corta (se cae OBS o internet) y vuelve antes, sigue siendo el mismo |
| `sin_strikes_dias` | `30` | Quien tenga strikes de estos días (reales o en sombra) no recibe VIP |
| `anuncio` | `"💎 ¡@{user} ahora es VIP…"` | Mensaje en el chat al dar VIP, con `{user}`, `{n}` y `{de}`. `""` = sin anuncio. Al quitarlo no se anuncia nada |
| `excluir` | `[]` | Logins que nunca reciben VIP automático, por ejemplo otros bots del canal |

- **Cuándo da y quita**: el VIP se da durante el directo, en cuanto alguien cumple la regla y el directo pasa de `duracion_min`, con un anuncio en el chat. Se quita al cerrar el directo, sin anunciarlo. Si apagas el bot nada más terminar, la revisión se hace al empezar el siguiente.
- **Solo toca lo suyo**: el bot recuerda a quién dio VIP y solo quita esos. Los que pones tú a mano no los toca nunca. Si quitas a mano un VIP que dio el bot, lo detecta al cerrar el directo y no se lo vuelve a dar (`!papoi vip incluir` lo deshace).
- **Moderación**: los VIP que dio el bot se moderan como cualquiera, y un strike real les quita el VIP. Nadie con strikes recientes recibe VIP. Los mods y el broadcaster no cuentan.
- **Límites de Twitch**: si Twitch dice que no quedan huecos de VIP en el canal, el bot avisa y no lo vuelve a intentar hasta el siguiente directo.
- **Permisos**: el modo `sombra` no necesita nada más. Para el modo `auto`, activa `[vip]` y ejecuta una vez `uv run papoibot auth-canal` con la cuenta del canal. Si el token no tiene los permisos de VIP, la categoría y el título siguen funcionando, y el VIP se queda en prueba con un aviso al arrancar.
- **Para empezar**: el historial empieza vacío, así que el primer aviso de «daría VIP» llega como pronto en el 5.º directo registrado. Mientras tanto, `!papoi vip <usuario>` enseña cómo va cada uno. Cuando los avisos te convenzan, para el bot, ejecuta `uv run papoibot auth-canal`, pon `modo = "auto"` y arráncalo otra vez (con el bot en marcha, su token viejo podría sobrescribir el nuevo al renovarse).
- **`anuncio` y `nombres_prohibidos`**: si el nombre contiene algo de `nombres_prohibidos` de `[eventos]`, el VIP se da igual, pero sin anuncio.

### Política de moderación (`policy.yaml`)

Define qué se modera: umbrales, AutoMod, strikes y timeouts, etiquetas de lo que *no* es infracción (`critica`, `juego`, `broma`), ejemplos permitidos, "falsos amigos" del juego y las categorías:

```yaml
umbrales:
  borrar: 0.85   # confianza mínima para borrar el mensaje y sumar un strike
  avisar: 0.50   # confianza mínima para avisar a los mods (sin borrar)

categorias:
  amenaza:
    descripcion: Amenazas o deseos de daño contra una persona real ...
    ejemplos: ["sé dónde vives", "ojalá te mueras", "kys"]
  groseria:
    activa: false   # true para borrar también las groserías usadas como exclamación
```

Después de editarla, usa `!papoi reload` en el chat.

## Calidad y evaluación

### Registro del chat y etiquetado

El bot guarda todo el chat en `logs/chat/AAAA-MM-DD.jsonl`: cada mensaje y, para los que revisa, su veredicto junto con el contexto que vio el modelo. Los archivos se borran pasados `retention_days` días.

Después de un stream:

```bash
uv run python scripts/etiquetar.py
```

Primero muestra lo que el bot borró o avisó y después una muestra de lo que dejó pasar. Cada mensaje etiquetado se añade a `eval/dataset.jsonl`, con los usuarios renombrados como `viewer1`, `viewer2`… y el canal como `streamer`. Al final indica cuántos borrados en sombra fueron injustos.

Opciones: `--muestra N` (mensajes que dejó pasar a revisar, 30 por defecto), `--canal <login>` (para anonimizarlo como `streamer`), `--dataset` y `--policy`.

### Banco de pruebas

`eval/dataset.jsonl` es el banco de pruebas: 189 mensajes etiquetados, de los cuales 83 no son infracción y el resto se reparte entre insulto (36), odio (15), amenaza (15), sexual (14), spam (13) y groserías (13). `eval/falsos_positivos.jsonl` reúne los casos que se guardan con `!papoi undo`.

Todas las evaluaciones necesitan `llama-server` en marcha, salvo `pytest`:

```bash
scripts/serve.sh   # en otra terminal

# Calidad: F1 al borrar y errores detallados
uv run python eval/run_eval.py --dataset eval/dataset.jsonl eval/falsos_positivos.jsonl --min-f1 0.97 --errores
# Ningún falso positivo conocido debe volver a borrarse
uv run python eval/run_eval.py --dataset eval/falsos_positivos.jsonl --max-inocentes 0
# Capacidad con 15 o más líneas de chat (--bloques K: contexto por bloques de 15 a 15+K)
uv run python eval/run_eval.py --bench 300
# ¿Decide igual que durante el stream? (--recortar 15: con solo 15 líneas de contexto)
uv run python eval/run_eval.py --replay logs/chat/AAAA-MM-DD.jsonl
# ¿La plantilla de chat del bot es idéntica a la del servidor?
uv run python eval/run_eval.py --check-template

# Pruebas unitarias
uv run pytest
```

`run_eval.py` sale con código 1 si no se cumple `--min-f1`, `--max-inocentes` o `--min-concordancia`, así que sirve como control antes de cambiar el modelo o la política. `--help` muestra el resto de opciones.

El banco empezó como un borrador. **Amplíalo con casos reales usando `scripts/etiquetar.py`**: las métricas solo valen tanto como el banco de pruebas.

### Rendimiento

`!papoi status` muestra cuánto tarda un mensaje en desaparecer del chat. La terminal desglosa ese tiempo por etapas: Twitch → bot, cola, modelo y borrado en Twitch.

Medido con `eval/run_eval.py --bench 300` en una RTX 5060 Ti, con al menos 15 líneas de chat por mensaje:

| Configuración | Modelo p50 / p95 | Capacidad |
|---|---|---|
| Original: 1 mensaje a la vez | 108 / 129 ms | 9,1 mensajes/s |
| Original: 2 workers en ráfaga | 212 / 247 ms | 9,3 mensajes/s |
| **Actual**: 1 worker, `--swa-full`, plantilla en el cliente y contexto por bloques | **39 / 73 ms** | **22,9 mensajes/s** |

Las optimizaciones que lo hacen posible:

- **`--swa-full`** (en `scripts/serve.sh`): guarda entera la caché de atención del modelo para reutilizar el principio de cada prompt. Es exacto (mismo F1) y usa algo más de VRAM.
- **Plantilla en el cliente**: el bot aplica la plantilla de chat por su cuenta en vez de pedírsela al servidor en cada mensaje, y al arrancar comprueba que el resultado es idéntico. Pasa de unos 11 a 13,2 mensajes/s.
- **Contexto por bloques** (`channel_context_extra = 7`): el contexto crece de 15 a 22 líneas antes de volver a empezar, así que mensajes seguidos comparten el principio del prompt. El modelo siempre ve al menos las 15 líneas más recientes. Pasa de 13,2 a 22,9 mensajes/s.
- **1 worker y 1 slot** (`workers = 1`, `PAPOI_PARALLEL=1`): con 2 peticiones a la vez la capacidad no sube (19,7 mensajes/s) y cada mensaje tarda más.
- **Contexto compacto**: las líneas de contexto (no el mensaje juzgado) se recortan a 200 caracteres y se limpian de spam de emojis, zalgo y letras "𝐞𝐬𝐩𝐞𝐜𝐢𝐚𝐥𝐞𝐬". Así, 22 líneas de spam ocupan 3000 tokens en vez de 18 000. Si aun así una petición no cabe, el mensaje se juzga solo, sin contexto.

## Privacidad y seguridad

- **Todo en local**: el modelo corre en tu GPU y los mensajes del chat no salen de tu PC hacia ningún servicio de IA. Solo el texto de `!sr` sale hacia Spotify (y hacia YouTube si es un link de YouTube), si las peticiones de canciones están activadas.
- **Secretos fuera del código**: el secreto de la app de Twitch y la contraseña de OBS van en `.env`. Los tokens OAuth (`.tokens.json`, `.tokens-canal.json` y `.tokens-spotify.json`), `config.toml`, `comandos.yaml`, la base de datos y los registros del chat están en `.gitignore`.
- **Permisos mínimos**: la cuenta del canal solo concede `channel:manage:broadcast`, más los permisos de VIP si activas el VIP automático; la moderación usa siempre la cuenta del bot.
- **Datos anonimizados**: los casos que pasan al banco de pruebas se guardan con los usuarios renombrados (`viewer1`, `viewer2`…, `streamer`).
- **Retención limitada**: el registro del chat se borra pasados `retention_days` días.
- **Respuestas sin memoria**: las [respuestas](#respuestas-respuestas) usan solo el chat reciente en memoria; no se guarda ningún perfil de nadie.
- **Asistencia para el VIP automático**: si está activado, la base de datos guarda solo el id y el nombre de quien vino a cada uno de los últimos directos (8 por defecto), sin textos ni número de mensajes, y a quién dio VIP el bot. Lo más antiguo se borra solo. A quien lo pida, un mod le borra los datos con `!papoi vip olvidar <usuario>` o deja de registrarle con `!papoi vip excluir <usuario>`.

## Estructura del proyecto

```text
papoibot/
├── src/papoibot/
│   ├── __init__.py        # punto de entrada del comando papoibot
│   ├── app.py             # bucle principal: chat → contexto → cola → modelo → decisión → acción
│   ├── twitch_io.py       # EventSub (chat, follows, subs, raids) y Helix (borrar, timeouts, AutoMod, chat, shoutouts)
│   ├── classifier.py      # cliente de llama-server y clasificador por probabilidades del primer token
│   ├── decide.py          # del veredicto a la acción: borrar, avisar o resolver AutoMod
│   ├── policy.py          # carga y validación de policy.yaml
│   ├── context.py         # memoria corta del chat que ve el modelo
│   ├── normalize.py       # normalización anti-evasión
│   ├── emotes.py          # emotes de 7TV, BTTV, FFZ y de otros canales
│   ├── waves.py           # detección de oleadas (raids, copypasta)
│   ├── store.py           # SQLite: strikes, incidentes, confianza, categorías, títulos, comandos, follows y asistencia
│   ├── chatlog.py         # registro diario del chat en JSONL
│   ├── anon.py            # anonimiza los ejemplos que van al banco de pruebas
│   ├── alerts.py          # avisos en la terminal y en Discord
│   ├── commands.py        # comandos !papoi
│   ├── chatcmds.py        # comandos para todo el chat: comandos.yaml, variables, cooldowns
│   ├── events.py          # agradecimientos: follows, raids, subs, regalos y bits
│   ├── games.py           # qué juego está abierto: procesos de Steam/Proton y tabla de juegos
│   ├── category.py        # cuándo cambiar la categoría: esperas, escenas y cambios a mano
│   ├── obs.py             # escena activa de OBS por obs-websocket
│   ├── spotify.py         # Web API de Spotify: autorización PKCE, búsqueda, cola y reproducción
│   ├── songs.py           # !sr y controles de música: links de Spotify y YouTube, esperas y límites
│   ├── titles.py          # títulos generados por el modelo: prompt con tu estilo y limpieza
│   ├── replies.py         # respuestas a menciones: detección, prompt y limpieza
│   ├── vip.py             # VIP automático: directos, asistencia y cuándo dar o quitar VIP
│   ├── metrics.py         # tiempos por etapa (p50 / p95)
│   └── config.py          # lectura de config.toml y .env
├── scripts/
│   ├── run.sh             # arranca llama-server y el bot
│   ├── serve.sh           # arranca solo llama-server
│   └── etiquetar.py       # etiquetado de casos reales
├── eval/
│   ├── run_eval.py        # calidad, capacidad y reproducción de streams
│   ├── dataset.jsonl      # banco de pruebas
│   └── falsos_positivos.jsonl
├── tests/                 # pruebas con pytest
├── assets/                # logo
├── docs/demo.svg
├── config.example.toml
├── comandos.example.yaml
├── policy.yaml
├── pyproject.toml
├── LICENSE
└── README.md
```

## Hoja de ruta

- [x] Moderación del chat con un modelo local y contexto.
- [x] Cambiar la categoría del stream automáticamente según el juego abierto en el PC y la escena de OBS.
- [x] Cambiar el título del stream desde el chat, a mano o con una propuesta del modelo local.
- [x] Agradecer follows, raids, subs y bits, y comandos para todo el chat (`!followage`, `!uptime`, `!so`, comandos de texto).
- [x] Peticiones de canciones a Spotify (`!sr`) y controles de música para mods.
- [ ] Otras utilidades de gestión del canal en la misma línea.

## Licencia

Distribuido bajo la licencia MIT. Consulta [`LICENSE`](LICENSE).

El modelo GGUF no forma parte del repositorio: se descarga aparte y se rige por su propia licencia (consulta la [ficha del modelo](https://huggingface.co/unsloth/gemma-4-E4B-it-qat-GGUF)).
