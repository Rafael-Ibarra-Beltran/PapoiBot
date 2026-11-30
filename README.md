# PapoiBot

[![Python](https://img.shields.io/badge/python-3.13%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Licencia: MIT](https://img.shields.io/badge/licencia-MIT-green.svg)](LICENSE)
[![llama.cpp](https://img.shields.io/badge/LLM-llama.cpp-000000)](https://github.com/ggml-org/llama.cpp)
[![Twitch](https://img.shields.io/badge/Twitch-EventSub-9146FF?logo=twitch&logoColor=white)](https://dev.twitch.tv/docs/eventsub/)

Bot de moderación para el chat de Twitch que corre en tu PC con un modelo de lenguaje local. También cambia la categoría del stream según el juego que tengas abierto o la escena de OBS, y el título desde el chat, escrito a mano o propuesto por el modelo con tu estilo.

PapoiBot lee cada mensaje junto con su contexto: el chat reciente, los mensajes anteriores del autor, el mensaje al que responde y el juego del stream. Borra insultos, odio, contenido sexual, amenazas y spam. Deja pasar la crítica, la violencia dentro del juego y las groserías usadas como exclamación. Los mensajes se clasifican en tu propia GPU y no se envían a ningún servicio de IA externo.

> [!NOTE]
> Es un proyecto personal y sencillo que hice para moderar mi propio canal de Twitch. Lo uso para hacer pruebas y ver qué se puede lograr con un modelo de lenguaje local; no es un producto terminado.

## Contenido

- [Características](#características)
- [Demo](#demo)
- [Cómo funciona](#cómo-funciona)
- [Stack tecnológico](#stack-tecnológico)
- [Requisitos](#requisitos)
- [Instalación](#instalación)
- [Uso](#uso)
- [Comandos](#comandos)
- [Configuración](#configuración)
- [Registro del chat y etiquetado](#registro-del-chat-y-etiquetado)
- [Evaluación](#evaluación)
- [Rendimiento](#rendimiento)
- [Estructura del proyecto](#estructura-del-proyecto)
- [Hoja de ruta](#hoja-de-ruta)
- [Licencia](#licencia)

## Características

- **Moderación con contexto**: el modelo ve de 15 a 22 líneas de chat, los mensajes anteriores del autor, la respuesta a la que contesta, el juego y el título del stream.
- **Modelo local y rápido**: Gemma 4 E4B (GGUF, 4 bits) sobre `llama-server`, con unos 3 GB de VRAM. En una RTX 5060 Ti, el modelo tarda una mediana de 39 ms por mensaje.
- **Política editable** en [`policy.yaml`](policy.yaml): define categorías, ejemplos, umbrales, timeouts y palabras del juego que no deben confundirse con violencia. Se recarga sin reiniciar el bot.
- **Anti-evasión**: entiende leetspeak, letras cirílicas o griegas, separadores, letras repetidas, caracteres invisibles, texto "zalgo" y mensajes partidos en varios.
- **Emotes de terceros**: reconoce los emotes de 7TV, BTTV y FrankerFaceZ, tanto globales como del canal, y no los confunde con texto ofensivo.
- **Strikes escalonados**: el primer strike solo borra, el segundo da 1 min de timeout, el tercero 10 min y a partir del cuarto 1 h. Caducan a las 24 h, y una ráfaga de mensajes en 30 s cuenta como un solo strike.
- **Detección de oleadas**: en raids y copypastas reutiliza el veredicto sin volver a llamar al modelo.
- **Integración con AutoMod**: rechaza o aprueba los mensajes que AutoMod retiene cuando la decisión está clara.
- **Modo sombra**: registra lo que haría sin borrar nada, para probarlo antes de activarlo.
- **Fallo abierto**: si el modelo se cae o se atrasa, el chat sigue funcionando y los mods reciben un aviso.
- **Categoría automática**: pone la categoría del stream según la escena de OBS o el juego abierto en el PC (Steam y Proton sin configurar nada) y vuelve a Just Chatting al cerrarlo. Respeta los cambios a mano.
- **Título del stream**: `!papoi titulo` lo cambia a mano o pide al modelo local una propuesta con el estilo de tus títulos anteriores, que se aplica solo si un mod la confirma.
- **Comandos para mods** (`!papoi`): estado, estadísticas, deshacer, perdonar, lista de confianza, recarga de la política, categoría y título del stream.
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
2. **Emotes como texto** (`emotes.py`): se quitan los emotes de 7TV, BTTV y FFZ. Las listas se descargan al arrancar y cada 30 min. Un mensaje que solo contiene palabras con forma de emote de otro canal (`sinsonyaPOTTY`) se juzga sin los mensajes previos del autor.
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

Además de moderar, el bot puede poner la categoría del stream según lo que estés mostrando:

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
3. **Sin nada**: `default` (Just Chatting).
4. **Esperas** (`category.py`): un juego cuenta tras 40 s abierto, y al cerrarlo se esperan 2 min antes de volver a Just Chatting. Así un crash o un reinicio no hacen saltar la categoría.
5. **Cambios a mano**: si cambias la categoría desde Twitch o con `!papoi categoria <nombre>`, el bot la respeta hasta que cambie el juego o la escena. Lo mismo con la que encuentre al arrancar si no hay ningún juego abierto ni escena de la lista; si los hay, pone la suya, porque la que había suele quedar del último stream. El bot reconoce sus propios cambios y no los confunde con los tuyos.
6. **Seguridad**: si Twitch no tiene la categoría de un juego, no se toca y sale un aviso. En modo sombra solo registra «cambiaría la categoría a …».

### Título del stream

El título solo cambia por comando, nunca solo:

1. **A mano**: `!papoi titulo <texto>` lo pone tal cual (Twitch admite hasta 140 caracteres).
2. **Generado** (`titles.py`): `!papoi titulo generar [idea]` le pide al mismo modelo local un título para el juego actual, imitando tus títulos anteriores: los 8 más recientes del canal y los ejemplos fijos de `[titulo]`. El bot guarda cada título que tiene el canal (lo lee cada 60 s) y, la primera vez, toma los de tus directos pasados. El modelo no repite un título que ya usaste y, si la respuesta no sirve, lo intenta otra vez.
3. **Confirmación**: la propuesta sale en el chat y solo se aplica con `!papoi titulo ok`, de cualquier mod o tuyo, durante 5 min.

El modelo tiene un solo hilo: mientras escribe el título (alrededor de un segundo), la revisión del chat espera.

## Stack tecnológico

| Área | Tecnología |
|---|---|
| Lenguaje | Python 3.13, `asyncio` |
| Twitch | [twitchAPI](https://github.com/Teekeks/pyTwitchAPI): EventSub por WebSocket, API Helix y OAuth (cuenta del bot y, para la categoría, cuenta del canal) |
| OBS | [simpleobsws](https://github.com/IRLToolkit/simpleobsws) sobre obs-websocket v5 (escena activa) |
| Modelo | [llama.cpp](https://github.com/ggml-org/llama.cpp) (`llama-server`) con [Gemma 4 E4B-it QAT](https://huggingface.co/unsloth/gemma-4-E4B-it-qat-GGUF) en GGUF |
| HTTP | [httpx](https://www.python-httpx.org/) |
| Configuración | TOML (`tomllib`), YAML ([PyYAML](https://pyyaml.org/)), validación con [pydantic](https://docs.pydantic.dev/) |
| Persistencia | SQLite (strikes, acciones y lista de confianza) y JSONL (registro del chat y banco de pruebas) |
| Terminal | [rich](https://github.com/Textualize/rich) |
| Integraciones | APIs públicas de 7TV, BTTV y FrankerFaceZ, y webhooks de Discord |
| Herramientas | [uv](https://docs.astral.sh/uv/), pytest y pytest-asyncio |

## Requisitos

- GPU con unos 3 GB de VRAM libres y llama.cpp compilado para ella, con `llama-server` en el `PATH`. Probado con CUDA en una NVIDIA RTX 5060 Ti.
- Python 3.13 o superior y [uv](https://docs.astral.sh/uv/).
- Bash para los scripts de `scripts/` (probado en Linux).
- Una cuenta de Twitch para el bot, con rol de moderador en tu canal, y una app registrada en la consola de desarrolladores de Twitch.
- Opcional, para la categoría automática: acceso a la cuenta del canal (para autorizarla una vez), OBS Studio 28 o superior (ya trae obs-websocket) si quieres usar escenas, y Steam para que los juegos se reconozcan solos. Funciona en Linux, porque lee los procesos de `/proc`.

## Instalación

1. Clona el repositorio e instala las dependencias:

   ```bash
   git clone https://github.com/<usuario>/papoibot.git
   cd papoibot
   uv sync
   ```

2. Crea una cuenta de Twitch para el bot (por ejemplo, `papoibot`) y hazla moderadora de tu canal con `/mod papoibot`.
3. Crea una app en <https://dev.twitch.tv/console/apps>:
   - URL de redirección OAuth: `http://localhost:17563`
   - Categoría: Chat Bot
4. Copia la configuración de ejemplo y rellena el `client_id` y tu canal:

   ```bash
   cp config.example.toml config.toml
   ```

   El secreto de la app va en un archivo `.env` junto a `config.toml`, con la línea `TWITCH_CLIENT_SECRET=...` (también vale la variable de entorno). Los dos archivos están en `.gitignore`.
5. Activa AutoMod y la lista de términos bloqueados en tu panel de creador. Esa capa retiene los mensajes antes de que se vean.
6. Descarga el modelo en `models/`:

   ```bash
   uvx --from huggingface_hub hf download unsloth/gemma-4-E4B-it-qat-GGUF gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf --local-dir models
   ```

La primera vez que arranques, se abrirá el navegador para autorizar. **Inicia sesión con la cuenta del bot, no con la tuya.** El token se guarda en `.tokens.json`.

Para la categoría automática hace falta además autorizar la cuenta del canal: ver [Categoría automática](#categoría-automática-categoria).

Cuando el bot necesita un permiso nuevo (por ejemplo, `moderator:manage:automod` para AutoMod), vuelve a abrir el navegador una vez. Si tu navegador tiene abierta la sesión de tu canal, autoriza desde una **ventana privada** o desde un perfil con la sesión del bot. Si autorizas por error con la cuenta del canal, el bot se detiene y te pide borrar `.tokens.json`.

## Uso

```bash
scripts/run.sh
```

El script arranca `llama-server` si no está en marcha y después el bot. Ctrl+C detiene ambos. Por defecto el bot arranca en **modo sombra**: registra lo que haría, pero no borra nada.

**Para quitar el modo sombra:** haz 2 streams en sombra y etiqueta sus borrados (ver [Registro del chat y etiquetado](#registro-del-chat-y-etiquetado)). Si ninguno fue injusto, pon `shadow = false`.

Todos los comandos, de chat y de terminal, están en [Comandos](#comandos).

### Mensajes en el chat

Con `chat = true` en `[bot]` (el valor por defecto), el bot escribe en el chat:

- las respuestas a `!papoi`;
- un aviso al borrar fuera del modo sombra: «@usuario, borré tu mensaje (categoría). Strike N». Manda como mucho un aviso por usuario cada minuto y 5 avisos cada 30 s, y ninguno por los mensajes de una oleada, para no inundar el chat en una raid;
- «PapoiBot activo» al arrancar, y un aviso si el modelo se cae o vuelve;
- «🎮 Categoría: …» cuando la categoría automática la cambia, solo en directo (`chat_template` en `[categoria]`).

Con `chat = false`, todo sale solo en la terminal y en Discord.

### Retraso del chat (opcional)

Twitch puede retrasar 2 s el chat para quien no es mod. Si el bot recibe los mensajes antes que los viewers, un mensaje borrado a tiempo nunca llega a verse. La documentación de Twitch no lo confirma, así que hay que comprobarlo:

1. Fuera de directo y con `shadow = false`, activa en el panel de creador el retraso de chat de 2 s.
2. Con una cuenta que no sea mod, manda 10 insultos claros. Con otra cuenta que tampoco sea mod, desde otro navegador o una ventana privada, mira el chat.
3. Déjalo activado si se cumplen las dos condiciones: la segunda cuenta no ve ninguno de los insultos y el total p95 de `!papoi status` es menor de 1,5 s. Si no, desactívalo.

## Comandos

### Comandos de chat

**Solo el broadcaster y los mods** pueden usarlos. Si los escribe cualquier otra persona, incluidos los VIPs y la lista de confianza, se tratan como un mensaje normal. Las respuestas salen en la terminal, en Discord y en el chat. `!papoi` sin nada más equivale a `!papoi status`, y un comando que no existe (o al que le falta el usuario) responde con la lista de comandos.

#### Estado

| Comando | Qué hace |
|---|---|
| `!papoi` / `!papoi status` | Modo sombra sí o no, estado del modelo, mensajes en cola, latencias p50/p95 de la decisión y del borrado completo, y acciones desde el inicio. El detalle por etapa (Twitch → bot, cola, modelo, borrado) va a la terminal y a Discord. |
| `!papoi stats` | Desde el arranque: mensajes vistos, revisados y sin revisar, borrados (reales y en sombra), avisos, mensajes en oleadas y mensajes de AutoMod aprobados y rechazados |
| `!papoi help` | Lista de comandos (también sale con cualquier comando desconocido) |

#### Moderación

| Comando | Qué hace |
|---|---|
| `!papoi shadow on` / `off` | Activa o desactiva el modo sombra sin reiniciar. En sombra el bot registra lo que haría, pero no borra, no da timeouts ni cambia la categoría |
| `!papoi undo <usuario>` | Deshace su último strike, con todos los mensajes de la ráfaga, y le quita el timeout. Guarda los mensajes como falso positivo en `eval/falsos_positivos.jsonl` para mejorar el bot |
| `!papoi perdonar <usuario>` | Retira todos sus strikes vigentes y el timeout, sin guardarlo como falso positivo |
| `!papoi strikes <usuario>` | Cuántos strikes vigentes tiene, en modo real y en sombra, y a las cuántas horas caducan |

#### Lista de confianza

| Comando | Qué hace |
|---|---|
| `!papoi confiar <usuario>` | Lo añade a la lista de confianza: sus mensajes solo generan avisos a los mods y nunca se borran. La lista se guarda en la base de datos |
| `!papoi desconfiar <usuario>` | Lo quita de la lista de confianza |

#### Política y emotes

| Comando | Qué hace |
|---|---|
| `!papoi reload` | Recarga `policy.yaml` y las listas de emotes de 7TV, BTTV y FFZ sin reiniciar. Si la política tiene un error, avisa y sigue con la anterior |

#### Categoría del stream

Necesitan la [categoría automática](#categoría-automática-categoria) activada. También valen con tilde: `!papoi categoría`.

| Comando | Qué hace |
|---|---|
| `!papoi categoria` | Estado: si es automática o está fija a mano, el juego detectado, la escena de OBS, la categoría que tocaría y la que hay en Twitch |
| `!papoi categoria <nombre>` | Pone esa categoría (nombre exacto de Twitch o, si no hay, el primer resultado de la búsqueda) y la deja fija hasta que cambie el juego o la escena. En modo sombra solo dice cuál pondría |
| `!papoi categoria auto` | Quita la categoría fija y vuelve al automático al momento |

#### Título del stream

Necesitan el token de la cuenta del canal (`uv run papoibot auth-canal`). También valen con tilde: `!papoi título`. En modo sombra, `generar` funciona, pero aplicar un título solo dice cuál pondría.

| Comando | Qué hace |
|---|---|
| `!papoi titulo` | Muestra el título actual y la propuesta pendiente, si hay una |
| `!papoi titulo <texto>` | Pone ese título tal cual, con sus `@`, emojis y espacios (máximo 140 caracteres) |
| `!papoi titulo generar [idea]` | El modelo local propone un título para el juego actual con el estilo de tus títulos anteriores. La idea es opcional: `!papoi titulo generar speedrun con amigos`. Otro `generar` da una propuesta nueva |
| `!papoi titulo ok` | Aplica la propuesta pendiente. Vale para cualquier mod o para ti, durante 5 min |

### Comandos de terminal

#### Bot

| Comando | Qué hace |
|---|---|
| `scripts/run.sh` | Arranca `llama-server` si no está en marcha y después el bot. Ctrl+C detiene los dos. Los argumentos pasan a `papoibot` |
| `scripts/serve.sh [modelo.gguf]` | Arranca solo `llama-server` en la GPU. Variables: `PAPOI_MODEL`, `PAPOI_LLAMA_PORT` (8091), `PAPOI_PARALLEL` (igual a `workers`) y `PAPOI_LLAMA_EXTRA` |
| `uv run papoibot [--config ruta]` | Arranca solo el bot, con `llama-server` ya en marcha. Por defecto lee `config.toml` |
| `uv run papoibot auth-canal` | Autoriza una vez la cuenta del canal para que el bot pueda cambiar la categoría. Guarda el token en `.tokens-canal.json` |

#### Etiquetado

| Comando | Qué hace |
|---|---|
| `uv run python scripts/etiquetar.py [logs...]` | Etiqueta casos reales del registro del chat y los añade, anonimizados, al banco de pruebas. Opciones: `--muestra N` (mensajes que dejó pasar a revisar, 30 por defecto), `--canal <login>` (para anonimizarlo como `streamer`), `--dataset` y `--policy` |

#### Evaluación y pruebas

Todas necesitan `llama-server` en marcha (`scripts/serve.sh`), salvo `pytest`. Ejemplos completos en [Evaluación](#evaluación).

| Comando | Qué hace |
|---|---|
| `uv run python eval/run_eval.py --dataset <archivos> [--errores] [--min-f1 X]` | Calidad: F1 al borrar sobre el banco de pruebas. `--errores` lista los fallos y `--min-f1` sale con código 1 si no llega |
| `uv run python eval/run_eval.py --dataset eval/falsos_positivos.jsonl --max-inocentes 0` | Comprueba que ningún falso positivo conocido se vuelve a borrar |
| `uv run python eval/run_eval.py --bench N [--bloques K]` | Capacidad: N mensajes con 15 líneas de chat (o contexto por bloques de 15 a 15+K) |
| `uv run python eval/run_eval.py --replay <logs> [--recortar N] [--min-concordancia X]` | Vuelve a clasificar un stream registrado y compara con lo que decidió en directo |
| `uv run python eval/run_eval.py --check-template` | Comprueba que la plantilla de chat que aplica el bot es idéntica a la del servidor |
| `uv run pytest` | Pruebas unitarias |

## Configuración

### `config.toml`

Parte de [`config.example.toml`](config.example.toml). Las opciones principales de `[bot]`:

| Opción | Por defecto | Descripción |
|---|---|---|
| `shadow` | `true` | Modo sombra: registra sin borrar |
| `chat` | `true` | El bot escribe en el chat |
| `automod` | `true` | Revisar los mensajes que retiene AutoMod |
| `discord_webhook` | `""` | Webhook opcional de un canal privado de mods |
| `workers` | `1` | Peticiones simultáneas al modelo; debe coincidir con `PAPOI_PARALLEL` de `scripts/serve.sh` |
| `channel_context` | `15` | Líneas de chat que ve el modelo como mínimo |
| `channel_context_extra` | `7` | Líneas extra del contexto por bloques (`0` = ventana fija) |
| `max_queue_age_s` | `3.0` | Los mensajes que esperan más pasan sin revisar (fallo abierto) |
| `retention_days` | `30` | Días que se conservan el registro del chat y la base de datos |

### Categoría automática (`[categoria]`)

Cómo decide la categoría: ver [Cómo funciona](#categoría-automática). Para activarla:

1. `uv run papoibot auth-canal`: inicia sesión con la **cuenta del canal**, no la del bot. Si el navegador tiene abierta la del bot, cierra sesión o usa otro perfil. Twitch solo deja cambiar la categoría y el título con un token del canal. Se guarda en `.tokens-canal.json` (en `.gitignore`), solo con el permiso `channel:manage:broadcast`, y sirve también para `!papoi titulo`. Si falta o caduca, el bot arranca igual, sin categoría automática ni cambios de título, y avisa.
2. Si usas escenas: en OBS, *Herramientas → Ajustes del servidor WebSocket*, activa el servidor y copia la contraseña a `.env` como `OBS_WEBSOCKET_PASSWORD=...`. Si OBS no está abierto, el bot sigue solo con los procesos y reconecta solo.
3. En `config.toml`, `enabled = true` en `[categoria]` (ver [`config.example.toml`](config.example.toml)).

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

El historial de títulos se guarda solo en la base de datos (los 20 últimos). Los ejemplos sirven para fijar un estilo que te guste aunque cambies de títulos.

### `policy.yaml`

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

## Registro del chat y etiquetado

El bot guarda todo el chat en `logs/chat/AAAA-MM-DD.jsonl`: cada mensaje y, para los que revisa, su veredicto junto con el contexto que vio el modelo. Los archivos se borran pasados `retention_days` días. `logs/` no se sube a git.

Después de un stream:

```bash
uv run python scripts/etiquetar.py
```

Primero muestra lo que el bot borró o avisó y después una muestra de lo que dejó pasar. Cada mensaje etiquetado se añade a `eval/dataset.jsonl`, con los usuarios renombrados como `viewer1`, `viewer2`… y tu canal como `streamer`. Al final indica cuántos borrados en sombra fueron injustos.

## Evaluación

`eval/dataset.jsonl` es el banco de pruebas: 189 mensajes etiquetados, de los cuales 83 no son infracción y el resto se reparte entre insulto (36), odio (15), amenaza (15), sexual (14), spam (13) y groserías (13). `eval/falsos_positivos.jsonl` reúne los casos que se guardan con `!papoi undo`.

```bash
scripts/serve.sh   # en otra terminal

# Calidad: F1 al borrar y errores detallados
uv run python eval/run_eval.py --dataset eval/dataset.jsonl eval/falsos_positivos.jsonl --min-f1 0.97 --errores
# Ningún falso positivo conocido debe volver a borrarse
uv run python eval/run_eval.py --dataset eval/falsos_positivos.jsonl --max-inocentes 0
# Capacidad con 15 o más líneas de chat
uv run python eval/run_eval.py --bench 300
# ¿Decide igual que durante el stream?
uv run python eval/run_eval.py --replay logs/chat/AAAA-MM-DD.jsonl
# ¿Cambia algo con solo 15 líneas de contexto?
uv run python eval/run_eval.py --replay logs/chat/AAAA-MM-DD.jsonl --recortar 15

# Pruebas unitarias
uv run pytest
```

`run_eval.py` sale con código 1 si no se cumple `--min-f1`, `--max-inocentes` o `--min-concordancia`, así que sirve como control antes de cambiar el modelo o la política.

El banco empezó como un borrador. **Amplíalo con casos reales usando `scripts/etiquetar.py`**: las métricas solo valen tanto como el banco de pruebas.

## Rendimiento

`!papoi status` muestra cuánto tarda un mensaje en desaparecer del chat. La terminal desglosa ese tiempo por etapas: Twitch → bot, cola, modelo y borrado en Twitch.

Medido con `eval/run_eval.py --bench 300` en una RTX 5060 Ti, con al menos 15 líneas de chat por mensaje:

| Configuración | Modelo p50 / p95 | Capacidad |
|---|---|---|
| Original: 1 mensaje a la vez | 108 / 129 ms | 9,1 mensajes/s |
| Original: 2 workers en ráfaga | 212 / 247 ms | 9,3 mensajes/s |
| **Actual**: 1 worker, `--swa-full`, plantilla en el cliente y contexto por bloques | **39 / 73 ms** | **22,9 mensajes/s** |

Lo que aporta cada cambio en el servidor actual:

| Configuración | Modelo p50 / p95 | Capacidad |
|---|---|---|
| Plantilla en el servidor, ventana de 15 líneas | 89–95 / ~105 ms | ~11 mensajes/s |
| Plantilla en el cliente | 75 / 83 ms | 13,2 mensajes/s |
| Contexto por bloques | 39 / 73 ms | 22,9 mensajes/s |

- **Plantilla en el cliente**: el bot aplica la plantilla de chat por su cuenta en vez de pedírsela al servidor en cada mensaje. Al arrancar comprueba que el resultado es idéntico al del servidor.
- **`--swa-full`** (en `scripts/serve.sh`): guarda entera la caché de atención del modelo para reutilizar el principio de cada prompt. Es exacto (mismo F1) y usa algo más de VRAM.
- **Contexto por bloques** (`channel_context_extra = 7`): el contexto crece de 15 a 22 líneas antes de volver a empezar, así que mensajes seguidos comparten el principio del prompt. El modelo siempre ve al menos las 15 líneas más recientes.
- **1 worker y 1 slot** (`workers = 1`, `PAPOI_PARALLEL=1`): con 2 peticiones a la vez la capacidad no sube (19,7 mensajes/s) y cada mensaje tarda más.
- **Contexto compacto**: las líneas de contexto (no el mensaje juzgado) se recortan a 200 caracteres y se limpian de spam de emojis, zalgo y letras "𝐞𝐬𝐩𝐞𝐜𝐢𝐚𝐥𝐞𝐬". Así, 22 líneas de spam ocupan 3000 tokens en vez de 18 000. Si aun así una petición no cabe, el mensaje se juzga solo, sin contexto.

## Estructura del proyecto

```text
papoibot/
├── src/papoibot/
│   ├── __init__.py        # punto de entrada del comando papoibot
│   ├── app.py             # bucle principal: chat → contexto → cola → modelo → decisión → acción
│   ├── twitch_io.py       # EventSub (lectura del chat) y Helix (borrar, timeouts, AutoMod, chat)
│   ├── classifier.py      # cliente de llama-server y clasificador por probabilidades del primer token
│   ├── decide.py          # del veredicto a la acción: borrar, avisar o resolver AutoMod
│   ├── policy.py          # carga y validación de policy.yaml
│   ├── context.py         # memoria corta del chat que ve el modelo
│   ├── normalize.py       # normalización anti-evasión
│   ├── emotes.py          # emotes de 7TV, BTTV, FFZ y de otros canales
│   ├── waves.py           # detección de oleadas (raids, copypasta)
│   ├── store.py           # SQLite: strikes, incidentes, lista de confianza, categorías y títulos
│   ├── chatlog.py         # registro diario del chat en JSONL
│   ├── anon.py            # anonimiza los ejemplos que van al banco de pruebas
│   ├── alerts.py          # avisos en la terminal y en Discord
│   ├── commands.py        # comandos !papoi
│   ├── games.py           # qué juego está abierto: procesos de Steam/Proton y tabla de juegos
│   ├── category.py        # cuándo cambiar la categoría: esperas, escenas y cambios a mano
│   ├── obs.py             # escena activa de OBS por obs-websocket
│   ├── titles.py          # títulos generados por el modelo: prompt con tu estilo y limpieza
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
├── docs/demo.svg
├── config.example.toml
├── policy.yaml
├── pyproject.toml
├── LICENSE
└── README.md
```

## Hoja de ruta

Además de moderar, se planea que PapoiBot ayude a gestionar el canal:

- [x] Cambiar la categoría del stream automáticamente según el juego abierto en el PC y la escena de OBS.
- [x] Cambiar el título del stream desde el chat, a mano o con una propuesta del modelo local.
- [ ] Otras utilidades de gestión del canal en la misma línea.

## Licencia

Distribuido bajo la licencia MIT. Consulta [`LICENSE`](LICENSE).

El modelo GGUF no forma parte del repositorio: se descarga aparte y se rige por su propia licencia (consulta la [ficha del modelo](https://huggingface.co/unsloth/gemma-4-E4B-it-qat-GGUF)).
