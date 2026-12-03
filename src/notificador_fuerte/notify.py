"""Cliente de org.freedesktop.Notifications para GNOME Shell.

Los hints que arma este módulo son los que lee el notification daemon
actual del shell. La urgencia 2 (critical) es la que se muestra con
No molestar activo y encima de una ventana a pantalla completa.
"""

from __future__ import annotations

import os
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

from jeepney import HeaderFields, MatchRule, Message, new_method_call
from jeepney.io.blocking import Proxy, open_dbus_connection
from jeepney.wrappers import MessageGenerator, unwrap_msg

NOTIFICATIONS_PATH = "/org/freedesktop/Notifications"
NOTIFICATIONS_BUS_NAME = "org.freedesktop.Notifications"
NOTIFICATIONS_INTERFACE = "org.freedesktop.Notifications"
NOTIFY_SIGNATURE = "susssasa{sv}i"

URGENCY_LOW = 0
URGENCY_NORMAL = 1
URGENCY_CRITICAL = 2
URGENCY_BY_NAME = {
    "low": URGENCY_LOW,
    "normal": URGENCY_NORMAL,
    "critical": URGENCY_CRITICAL,
}

DEFAULT_APP_NAME = "notificar"

# Motivos de NotificationClosed, tal como los define la spec.
CLOSED_REASONS = {
    1: "expired",
    2: "dismissed",
    3: "closed",
    4: "undefined",
}


class NotifyError(Exception):
    """Fallo al hablar con el bus o con el servidor de notificaciones."""


class SessionBusUnavailable(NotifyError):
    """No hay un bus de sesión al que conectarse."""


class Notifications(MessageGenerator):
    interface = NOTIFICATIONS_INTERFACE

    def __init__(self) -> None:
        super().__init__(
            object_path=NOTIFICATIONS_PATH,
            bus_name=NOTIFICATIONS_BUS_NAME,
        )

    def CloseNotification(self, notification_id: int) -> Message:
        return new_method_call(self, "CloseNotification", "u", (notification_id,))

    def GetCapabilities(self) -> Message:
        return new_method_call(self, "GetCapabilities")

    def GetServerInformation(self) -> Message:
        return new_method_call(self, "GetServerInformation")


@dataclass(frozen=True)
class NotificationRequest:
    """Pedido de Notify ya validado, listo para serializar."""

    summary: str
    body: str = ""
    app_name: str = DEFAULT_APP_NAME
    replaces_id: int = 0
    app_icon: str = ""
    actions: tuple[tuple[str, str], ...] = ()
    urgency: int = URGENCY_NORMAL
    # GNOME Shell recibe este valor y hoy no lo aplica. Se envía igual
    # porque es un parámetro del método Notify.
    expire_timeout_ms: int = -1
    image_path: str | None = None
    sound_file: str | None = None
    sound_name: str | None = None
    desktop_entry: str | None = None
    resident: bool = False
    transient: bool = False
    privacy_scope: str | None = None
    extra_hints: tuple[tuple[str, str, bool | int | str], ...] = ()

    def __post_init__(self) -> None:
        if self.urgency not in (URGENCY_LOW, URGENCY_NORMAL, URGENCY_CRITICAL):
            raise ValueError("urgency must be 0, 1 or 2")
        if self.expire_timeout_ms < -1:
            raise ValueError("expire_timeout_ms must be >= -1")
        if self.replaces_id < 0 or self.replaces_id > 0xFFFFFFFF:
            raise ValueError("replaces_id is out of range")
        if self.privacy_scope not in (None, "user", "system"):
            raise ValueError("privacy_scope must be user or system")

    def hints(self) -> dict[str, tuple[str, bool | int | str]]:
        hints: dict[str, tuple[str, bool | int | str]] = {
            "urgency": ("y", self.urgency),
        }
        if self.desktop_entry is not None:
            hints["desktop-entry"] = ("s", self.desktop_entry)
        if self.image_path is not None:
            hints["image-path"] = ("s", self.image_path)
        if self.sound_file is not None:
            hints["sound-file"] = ("s", self.sound_file)
        if self.sound_name is not None:
            hints["sound-name"] = ("s", self.sound_name)
        if self.resident:
            hints["resident"] = ("b", True)
        if self.transient:
            hints["transient"] = ("b", True)
        if self.privacy_scope is not None:
            hints["x-gnome-privacy-scope"] = ("s", self.privacy_scope)
        for key, signature, value in self.extra_hints:
            hints[key] = (signature, value)
        return hints

    def action_list(self) -> list[str]:
        flat: list[str] = []
        for action_id, label in self.actions:
            flat.extend((action_id, label))
        return flat


def prepare_desktop_entry(value: str) -> str:
    """Saca el sufijo .desktop: el shell lo agrega al buscar la app."""

    entry = value.strip()
    if entry.endswith(".desktop"):
        entry = entry[: -len(".desktop")]
    if not entry:
        raise ValueError("desktop entry is empty")
    return entry


def prepare_file_or_icon(value: str) -> str:
    """Devuelve una ruta absoluta si el valor es un archivo existente.

    GNOME trata image-path y app_icon como file://, ruta absoluta o
    nombre de icono del tema. Una ruta relativa no le sirve.
    """

    if "://" in value:
        return value
    path = Path(value).expanduser()
    if path.exists():
        return str(path.resolve())
    if value.startswith("~"):
        return str(path)
    return value


def notification_message(request: NotificationRequest) -> Message:
    """Arma el mensaje Notify sin enviarlo."""

    notifications = Notifications()
    return new_method_call(
        notifications,
        "Notify",
        NOTIFY_SIGNATURE,
        (
            request.app_name,
            request.replaces_id,
            request.app_icon,
            request.summary,
            request.body,
            request.action_list(),
            request.hints(),
            request.expire_timeout_ms,
        ),
    )


@contextmanager
def _session() -> Iterator[object]:
    try:
        connection = open_dbus_connection()
    except KeyError as exc:
        raise SessionBusUnavailable("DBUS_SESSION_BUS_ADDRESS is not set") from exc
    except OSError as exc:
        raise SessionBusUnavailable(str(exc)) from exc
    with connection:
        yield connection


def send_notification(
    request: NotificationRequest,
    *,
    wait: bool = False,
) -> tuple[int, str | None]:
    """Envía la notificación y, si wait, espera acción o cierre.

    La espera usa la misma conexión: GNOME emite ActionInvoked y
    NotificationClosed solo al emisor.
    """

    message = notification_message(request)
    with _session() as connection:
        if not wait:
            notification_id, = unwrap_msg(connection.send_and_get_reply(message))
            return notification_id, None

        rule = MatchRule(
            type="signal",
            interface=NOTIFICATIONS_INTERFACE,
            path=NOTIFICATIONS_PATH,
        )
        with connection.filter(rule, bufsize=32) as queue:
            notification_id, = unwrap_msg(connection.send_and_get_reply(message))
            outcome = _wait_for_outcome(connection, queue, notification_id)
            return notification_id, outcome


def close_notification(notification_id: int) -> None:
    with _session() as connection:
        proxy = Proxy(Notifications(), connection)
        proxy.CloseNotification(notification_id)


def get_capabilities() -> list[str]:
    with _session() as connection:
        proxy = Proxy(Notifications(), connection)
        capabilities, = proxy.GetCapabilities()
        return list(capabilities)


def get_server_information() -> tuple[str, str, str, str]:
    with _session() as connection:
        proxy = Proxy(Notifications(), connection)
        name, vendor, version, spec_version = proxy.GetServerInformation()
        return name, vendor, version, spec_version


def _wait_for_outcome(connection, queue, notification_id: int) -> str:
    while True:
        message = connection.recv_until_filtered(queue)
        member = message.header.fields.get(HeaderFields.member)
        if not message.body or message.body[0] != notification_id:
            continue
        if member == "ActionInvoked":
            return f"action {message.body[1]}"
        if member == "NotificationClosed":
            reason = CLOSED_REASONS.get(message.body[1], "undefined")
            return f"closed {reason}"


def session_bus_is_set() -> bool:
    return bool(os.environ.get("DBUS_SESSION_BUS_ADDRESS"))
