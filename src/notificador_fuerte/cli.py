"""Línea de comandos de notificar."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

from jeepney import DBusErrorResponse

from notificador_fuerte.notify import (
    DEFAULT_APP_NAME,
    URGENCY_BY_NAME,
    NotificationRequest,
    SessionBusUnavailable,
    close_notification,
    get_capabilities,
    get_server_information,
    prepare_desktop_entry,
    prepare_file_or_icon,
    send_notification,
)

_HINT_TYPES = ("byte", "bool", "int32", "string")

_EPILOG = """
ejemplos:
  notificar "Backup terminado"
  notificar --ignore-dnd --body "Queda 1 GiB en /" "Disco casi lleno"
  notificar --urgency low --transient "Aviso"
  notificar close 42
  notificar capabilities
  notificar server

close, capabilities y server son subcomandos cuando van primero.
Un título igual a uno de esos nombres se pasa detrás de --:
  notificar -- close
"""


class CliError(Exception):
    """El pedido no se puede armar. El mensaje ya está en español."""


@dataclass(frozen=True)
class SendOptions:
    request: NotificationRequest
    print_id: bool
    wait: bool


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    try:
        return _dispatch(argv)
    except KeyboardInterrupt:
        print(file=sys.stderr)
        return 130


def _dispatch(argv: list[str]) -> int:
    if argv[:1] == ["close"]:
        return _close(argv[1:])
    if argv[:1] == ["capabilities"]:
        return _capabilities(argv[1:])
    if argv[:1] == ["server"]:
        return _server(argv[1:])
    return _send(argv)


def _send_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="notificar",
        description=(
            "Envía una notificación a GNOME Shell. "
            "Los flags cubren lo que el shell lee del protocolo freedesktop."
        ),
        epilog=_EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("summary", metavar="TITULO", help="Título de la notificación")
    parser.add_argument(
        "-b",
        "--body",
        help="Cuerpo. Acepta markup Pango (b, i, u, s, span). Usá - para leer stdin",
    )
    parser.add_argument(
        "--urgency",
        choices=tuple(URGENCY_BY_NAME),
        help="Urgencia. critical ignora No molestar. Por defecto: normal",
    )
    parser.add_argument(
        "--ignore-dnd",
        action="store_true",
        help=(
            "Equivale a --urgency critical: el banner aparece con No molestar "
            "y encima de una ventana a pantalla completa"
        ),
    )
    parser.add_argument(
        "--app",
        default=DEFAULT_APP_NAME,
        help=f"Nombre de la aplicación emisora. Por defecto: {DEFAULT_APP_NAME}",
    )
    parser.add_argument(
        "--icon",
        default="",
        help=(
            "Icono de la app: nombre del tema, ruta o file://. "
            "GNOME lo usa solo si no resuelve un archivo .desktop"
        ),
    )
    parser.add_argument(
        "--desktop-entry",
        help=(
            "Id del .desktop, con o sin sufijo. Agrupa la notificación bajo esa app "
            "y hereda su política de Ajustes"
        ),
    )
    parser.add_argument(
        "--image",
        help="Imagen de la notificación: ruta, file:// o nombre de icono",
    )
    parser.add_argument("--sound-file", help="Ruta de un archivo de sonido")
    parser.add_argument(
        "--sound-name",
        help="Nombre de un sonido del tema, por ejemplo message-new-instant",
    )
    parser.add_argument(
        "--action",
        action="append",
        default=[],
        metavar="ID:ETIQUETA",
        help="Botón. Se puede repetir. GNOME muestra bien hasta 3",
    )
    parser.add_argument(
        "--default-action",
        metavar="ETIQUETA",
        help="Acción al hacer clic en la notificación. No se muestra como botón",
    )
    parser.add_argument(
        "--resident",
        action="store_true",
        help="No cerrar la notificación al pulsar una acción",
    )
    parser.add_argument(
        "--transient",
        action="store_true",
        help="Mostrar solo el banner, sin dejarla en la lista",
    )
    parser.add_argument(
        "--privacy",
        choices=("user", "system"),
        help="Ámbito de privacidad que lee GNOME: user o system",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=-1,
        metavar="MS",
        help=(
            "Milisegundos hasta caducar. -1 deja la decisión al servidor y 0 pide "
            "que no caduque. GNOME Shell actual ignora este valor"
        ),
    )
    parser.add_argument(
        "--replace",
        type=int,
        default=0,
        metavar="ID",
        help="Id de una notificación a reemplazar. 0 crea una nueva",
    )
    parser.add_argument(
        "--hint",
        action="append",
        default=[],
        metavar="CLAVE:TIPO:VALOR",
        help=(
            "Hint extra. Tipo: byte, bool, int32 o string. "
            "Si la clave ya existe, este valor la pisa"
        ),
    )
    parser.add_argument(
        "--print-id",
        action="store_true",
        help="Imprime el id que devuelve el servidor",
    )
    parser.add_argument(
        "--wait",
        action="store_true",
        help=(
            "Espera una acción o el cierre e imprime "
            "'action <id>' o 'closed <motivo>'"
        ),
    )
    return parser


def request_from_argv(
    argv: list[str],
    *,
    stdin_text: str | None = None,
) -> SendOptions:
    parser = _send_parser()
    args = parser.parse_args(argv)
    urgency_name = _urgency_name(args.ignore_dnd, args.urgency)
    if args.timeout < -1:
        raise CliError("--timeout tiene que ser -1, 0 o un entero positivo")
    if args.replace < 0 or args.replace > 0xFFFFFFFF:
        raise CliError("--replace tiene que ser un entero entre 0 y 4294967295")

    actions = [_parse_action(raw) for raw in args.action]
    if args.default_action is not None:
        label = args.default_action.strip()
        if not label:
            raise CliError("--default-action necesita una etiqueta")
        actions.append(("default", label))
    _reject_duplicate_actions(actions)

    body = _read_body(args.body, stdin_text)
    desktop_entry = None
    if args.desktop_entry is not None:
        try:
            desktop_entry = prepare_desktop_entry(args.desktop_entry)
        except ValueError as exc:
            raise CliError("--desktop-entry está vacío") from exc

    request = NotificationRequest(
        summary=args.summary,
        body=body,
        app_name=args.app,
        replaces_id=args.replace,
        app_icon=prepare_file_or_icon(args.icon) if args.icon else "",
        actions=tuple(actions),
        urgency=URGENCY_BY_NAME[urgency_name],
        expire_timeout_ms=args.timeout,
        image_path=prepare_file_or_icon(args.image) if args.image else None,
        sound_file=prepare_file_or_icon(args.sound_file) if args.sound_file else None,
        sound_name=args.sound_name or None,
        desktop_entry=desktop_entry,
        resident=args.resident,
        transient=args.transient,
        privacy_scope=args.privacy,
        extra_hints=tuple(_parse_hint(raw) for raw in args.hint),
    )
    return SendOptions(request=request, print_id=args.print_id, wait=args.wait)


def _urgency_name(ignore_dnd: bool, urgency: str | None) -> str:
    if ignore_dnd and urgency is not None and urgency != "critical":
        raise CliError("--ignore-dnd no se puede combinar con --urgency distinto de critical")
    if ignore_dnd:
        return "critical"
    if urgency is None:
        return "normal"
    return urgency


def _parse_action(raw: str) -> tuple[str, str]:
    if ":" not in raw:
        raise CliError(f"La acción {raw!r} tiene que ser ID:ETIQUETA")
    action_id, label = raw.split(":", 1)
    action_id = action_id.strip()
    label = label.strip()
    if not action_id or not label:
        raise CliError(f"La acción {raw!r} tiene que ser ID:ETIQUETA")
    if action_id == "default":
        raise CliError("El id default se define con --default-action")
    return action_id, label


def _reject_duplicate_actions(actions: list[tuple[str, str]]) -> None:
    seen: set[str] = set()
    for action_id, _label in actions:
        if action_id in seen:
            raise CliError(f"La acción {action_id!r} está repetida")
        seen.add(action_id)


def _read_body(body: str | None, stdin_text: str | None) -> str:
    if body is None:
        return ""
    if body != "-":
        return body
    if stdin_text is None:
        stdin_text = sys.stdin.read()
    return stdin_text.removesuffix("\n")


def _parse_hint(raw: str) -> tuple[str, str, bool | int | str]:
    parts = raw.split(":", 2)
    if len(parts) != 3 or not parts[0] or not parts[1]:
        raise CliError(
            "El hint tiene que ser CLAVE:TIPO:VALOR, con tipo byte, bool, int32 o string"
        )
    key, type_name, value = parts
    if type_name not in _HINT_TYPES:
        raise CliError(
            f"Tipo de hint desconocido: {type_name!r}. Usá byte, bool, int32 o string"
        )
    try:
        signature, parsed = _parse_hint_value(type_name, value)
    except ValueError as exc:
        raise CliError(f"Valor inválido para el hint {key!r}: {value!r}") from exc
    return key, signature, parsed


def _parse_hint_value(type_name: str, raw: str) -> tuple[str, bool | int | str]:
    if type_name == "string":
        return "s", raw
    if type_name == "byte":
        number = int(raw, 10)
        if not 0 <= number <= 255:
            raise ValueError(raw)
        return "y", number
    if type_name == "int32":
        number = int(raw, 10)
        if not -2147483648 <= number <= 2147483647:
            raise ValueError(raw)
        return "i", number
    if type_name == "bool":
        normalized = raw.lower()
        if normalized in {"true", "yes", "1"}:
            return "b", True
        if normalized in {"false", "no", "0"}:
            return "b", False
        raise ValueError(raw)
    raise ValueError(type_name)


def _send(argv: list[str]) -> int:
    try:
        options = request_from_argv(argv)
    except CliError as exc:
        print(f"notificar: {exc}", file=sys.stderr)
        return 1
    try:
        notification_id, outcome = send_notification(options.request, wait=options.wait)
    except SessionBusUnavailable:
        _print_no_session_bus()
        return 1
    except DBusErrorResponse as exc:
        _print_dbus_error(exc)
        return 1
    if options.print_id:
        print(notification_id)
    if outcome is not None:
        print(outcome)
    return 0


def _close(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="notificar close",
        description="Cierra una notificación por el id que devolvió el servidor.",
    )
    parser.add_argument("notification_id", metavar="ID", type=int)
    args = parser.parse_args(argv)
    if args.notification_id < 1 or args.notification_id > 0xFFFFFFFF:
        print(
            "notificar: el id tiene que ser un entero entre 1 y 4294967295",
            file=sys.stderr,
        )
        return 1
    try:
        close_notification(args.notification_id)
    except SessionBusUnavailable:
        _print_no_session_bus()
        return 1
    except DBusErrorResponse as exc:
        _print_dbus_error(exc)
        return 1
    return 0


def _capabilities(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="notificar capabilities",
        description="Muestra las capacidades que anuncia el servidor de notificaciones.",
    )
    parser.parse_args(argv)
    try:
        capabilities = get_capabilities()
    except SessionBusUnavailable:
        _print_no_session_bus()
        return 1
    except DBusErrorResponse as exc:
        _print_dbus_error(exc)
        return 1
    for capability in capabilities:
        print(capability)
    return 0


def _server(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="notificar server",
        description="Muestra nombre, proveedor, versión y spec del servidor.",
    )
    parser.parse_args(argv)
    try:
        name, vendor, version, spec_version = get_server_information()
    except SessionBusUnavailable:
        _print_no_session_bus()
        return 1
    except DBusErrorResponse as exc:
        _print_dbus_error(exc)
        return 1
    print(f"nombre: {name}")
    print(f"proveedor: {vendor}")
    print(f"versión: {version}")
    print(f"especificación: {spec_version}")
    return 0


def _print_no_session_bus() -> None:
    print(
        "No hay un bus de sesión D-Bus. Ejecutá notificar dentro de la sesión de GNOME.",
        file=sys.stderr,
    )


def _print_dbus_error(exc: DBusErrorResponse) -> None:
    detail = exc.data[0] if exc.data else exc.name
    print(f"El servidor de notificaciones rechazó el pedido: {detail}", file=sys.stderr)
