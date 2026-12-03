# notificar

Comando para emitir notificaciones de GNOME Shell desde la consola. Habla por D-Bus con `org.freedesktop.Notifications`, el servidor que implementa el shell.

## Instalación

```bash
pipx install notificador-fuerte
```

Para trabajar sobre un clon y que el comando use esos cambios:

```bash
pipx install --editable .
```

Si cambia un `.py`, el próximo `notificar` ya toma el cambio. Si cambia el punto de entrada en `pyproject.toml`, hay que volver a instalar.

## Uso

```bash
notificar "Backup terminado"
notificar --ignore-dnd --body "Queda 1 GiB en /" "Disco casi lleno"
notificar --urgency low --transient --sound-name message-new-instant "Aviso"
notificar --desktop-entry org.gnome.Nautilus --image /tmp/foto.png \
  --action open:Abrir --default-action Ver --wait --print-id "Listo"
notificar close 42
notificar capabilities
notificar server
```

`close`, `capabilities` y `server` son subcomandos cuando van primero. Un título igual a uno de esos nombres se pasa detrás de `--`:

```bash
notificar -- close
```

`--body -` lee el cuerpo desde stdin. La ayuda completa está en `notificar --help`.

## No molestar

`--ignore-dnd` (o `--urgency critical`) manda la urgencia crítica. GNOME muestra ese banner aunque No molestar esté activo, y también encima de una ventana a pantalla completa.

Eso no salta el apagado por aplicación. Si en Ajustes las notificaciones de esa app están desactivadas, GNOME descarta también la crítica. Sin `--desktop-entry`, la notificación no queda atada a una app de Ajustes.

## Opciones que GNOME aplica

- Título, cuerpo con markup Pango (`b`, `i`, `u`, `s`, `span`) y botones (`--action ID:ETIQUETA`).
- `--default-action` es el clic sobre la notificación. No se muestra como botón.
- `--icon`: icono de la fuente. GNOME lo usa solo si no resuelve un `.desktop`.
- `--desktop-entry`: id de la app, con o sin sufijo `.desktop`. Agrupa la notificación bajo esa app, usa su icono y hereda su política.
- `--image`: imagen de la notificación (ruta, `file://` o nombre de icono).
- `--sound-file` y `--sound-name`.
- `--resident`: no se cierra al pulsar una acción.
- `--transient`: solo el banner, no queda en la lista.
- `--privacy user|system`.
- `--replace ID` actualiza una notificación ya emitida.
- `--timeout` milisegundos (`-1` decisión del servidor, `0` pedir que no caduque).
- `--hint CLAVE:TIPO:VALOR` para un hint que no tenga flag propio. Tipos: `byte`, `bool`, `int32`, `string`. Si la clave ya existe, este valor la pisa.
- `--print-id` imprime el id. `--wait` espera en la misma conexión y escribe `action <id>` o `closed expired|dismissed|closed|undefined`.

`notificar capabilities` lista lo que anuncia el servidor. Hoy GNOME anuncia `actions`, `body`, `body-markup`, `icon-static`, `persistence` y `sound`. No anuncia iconos en los botones, ni enlaces, ni imágenes dentro del cuerpo.

## Límites

- GNOME Shell recibe `--timeout` y no lo usa. El banner dura lo que decide el shell según la urgencia.
- La guía de GNOME pide como mucho 3 botones. El comando no corta la lista.
- `--resident` junto con `--desktop-entry` de la app que tiene el foco: GNOME no muestra el banner.
- `--wait` se entera de un clic solo si hay una acción (un botón o `--default-action`). Sin acción default, el clic puede abrir la app del `.desktop` y el comando sigue hasta que la notificación se cierre.
- `--hint` puede mandar campos que este GNOME ignora, como `category`, la posición o `suppress-sound`. No tienen flag propio porque el daemon actual no los lee.

## Desarrollo

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```
