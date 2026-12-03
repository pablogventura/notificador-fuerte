import os

import pytest
from jeepney import HeaderFields, Message

from notificador_fuerte.cli import CliError, request_from_argv
from notificador_fuerte.notify import (
    get_capabilities,
    notification_message,
    session_bus_is_set,
)


def _decoded(message):
    return Message.from_buffer(message.serialise(serial=1)).body


def test_ignore_dnd_is_critical_urgency_on_the_wire():
    options = request_from_argv(["--ignore-dnd", "--timeout", "0", "Disco casi lleno"])
    message = notification_message(options.request)

    assert message.header.fields[HeaderFields.signature] == "susssasa{sv}i"
    (
        app_name,
        replaces_id,
        app_icon,
        summary,
        body,
        actions,
        hints,
        timeout,
    ) = _decoded(message)

    assert app_name == "notificar"
    assert replaces_id == 0
    assert app_icon == ""
    assert summary == "Disco casi lleno"
    assert body == ""
    assert actions == []
    assert hints["urgency"] == ("y", 2)
    assert timeout == 0


def test_default_urgency_is_normal_and_timeout_uses_server_default():
    options = request_from_argv(["Hola"])
    _app, _replaces, _icon, _summary, _body, _actions, hints, timeout = _decoded(
        notification_message(options.request)
    )

    assert hints["urgency"] == ("y", 1)
    assert timeout == -1
    assert "resident" not in hints
    assert "transient" not in hints


def test_actions_hints_and_desktop_entry_roundtrip():
    options = request_from_argv(
        [
            "--urgency",
            "low",
            "--app",
            "backup",
            "--icon",
            "dialog-warning",
            "--desktop-entry",
            "org.gnome.Nautilus.desktop",
            "--sound-name",
            "message-new-instant",
            "--action",
            "open:Abrir",
            "--action",
            "later:Más tarde",
            "--default-action",
            "Ver",
            "--resident",
            "--transient",
            "--privacy",
            "system",
            "--replace",
            "7",
            "--timeout",
            "5000",
            "--body",
            "detalle",
            "--hint",
            "category:string:email.arrived",
            "--hint",
            "suppress-sound:bool:true",
            "Listo",
        ]
    )
    (
        app_name,
        replaces_id,
        app_icon,
        summary,
        body,
        actions,
        hints,
        timeout,
    ) = _decoded(notification_message(options.request))

    assert app_name == "backup"
    assert replaces_id == 7
    assert app_icon == "dialog-warning"
    assert summary == "Listo"
    assert body == "detalle"
    assert actions == ["open", "Abrir", "later", "Más tarde", "default", "Ver"]
    assert hints["urgency"] == ("y", 0)
    assert hints["desktop-entry"] == ("s", "org.gnome.Nautilus")
    assert hints["sound-name"] == ("s", "message-new-instant")
    assert hints["resident"] == ("b", True)
    assert hints["transient"] == ("b", True)
    assert hints["x-gnome-privacy-scope"] == ("s", "system")
    assert hints["category"] == ("s", "email.arrived")
    assert hints["suppress-sound"] == ("b", True)
    assert timeout == 5000


def test_hint_overrides_urgency():
    options = request_from_argv(
        ["--ignore-dnd", "--hint", "urgency:byte:0", "Hola"]
    )
    hints = notification_message(options.request).body[6]

    assert hints["urgency"] == ("y", 0)


def test_existing_image_is_sent_as_absolute_path(tmp_path):
    image = tmp_path / "foto.png"
    image.write_bytes(b"png")
    options = request_from_argv(["--image", str(image), "Foto"])
    hints = _decoded(notification_message(options.request))[6]

    assert hints["image-path"] == ("s", str(image.resolve()))


def test_ignore_dnd_rejects_another_urgency():
    with pytest.raises(CliError):
        request_from_argv(["--ignore-dnd", "--urgency", "low", "Hola"])


def test_default_action_id_is_reserved():
    with pytest.raises(CliError):
        request_from_argv(["--action", "default:Abrir", "Hola"])


def test_body_stdin_drops_a_single_trailing_newline():
    options = request_from_argv(
        ["--body", "-", "Hola"],
        stdin_text="linea\n",
    )

    assert options.request.body == "linea"


@pytest.mark.skipif(not session_bus_is_set(), reason="no hay bus de sesión")
def test_live_server_advertises_body():
    assert os.environ["DBUS_SESSION_BUS_ADDRESS"]
    assert "body" in get_capabilities()
