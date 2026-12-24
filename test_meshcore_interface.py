import argparse
import asyncio
import configparser
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock, patch

from meshcore import EventType
from meshtastic import BROADCAST_NUM

import config_init
from meshcore_interface import MeshCoreInterface


class FakeCommands:
    def __init__(self):
        self.direct = []
        self.channels = []

    async def send_msg(self, contact, text):
        self.direct.append((contact, text))
        return SimpleNamespace(
            type=EventType.MSG_SENT,
            payload={"expected_ack": b"\x12\x34"},
        )

    async def send_chan_msg(self, channel, text):
        self.channels.append((channel, text))
        return SimpleNamespace(type=EventType.OK, payload={})


class FakeClient:
    def __init__(self):
        self.contacts = {
            "aabbccddeeff": {
                "public_key": "aabbccddeeff",
                "adv_name": "Remote Node",
                "last_advert": 1234,
                "type": 1,
            }
        }
        self.self_info = {"public_key": "001122334455"}
        self.commands = FakeCommands()

    def get_contact_by_key_prefix(self, prefix):
        return next(
            (
                contact
                for key, contact in self.contacts.items()
                if key.startswith(prefix)
            ),
            None,
        )


def make_interface():
    interface = MeshCoreInterface.__new__(MeshCoreInterface)
    interface.public_channel = 2
    interface.nodes = {}
    interface.myInfo = SimpleNamespace(my_node_num=None)
    cast(Any, interface)._client = FakeClient()
    interface._event_type = EventType
    interface._receive_callback = None
    return interface


class MeshCoreInterfaceTests(unittest.TestCase):
    def test_contacts_are_exposed_as_bbs_nodes(self):
        interface = make_interface()

        interface._refresh_nodes()

        self.assertEqual(interface.myInfo.my_node_num, "001122334455")
        node = interface.nodes["aabbccddeeff"]
        self.assertEqual(node["num"], "aabbccddeeff")
        self.assertEqual(node["lastHeard"], 1234)
        self.assertEqual(node["user"]["longName"], "Remote Node")
        self.assertEqual(node["user"]["hwModel"], "MeshCore")

    def test_contact_message_is_translated_to_existing_packet_shape(self):
        interface = make_interface()
        interface._refresh_nodes()
        received = []
        interface.set_receive_callback(lambda packet, adapter: received.append((packet, adapter)))
        event = SimpleNamespace(
            payload={"pubkey_prefix": "aabbcc", "text": "Q"}
        )

        asyncio.run(interface._handle_contact_message(event))

        packet, adapter = received[0]
        self.assertIs(adapter, interface)
        self.assertEqual(packet["from"], "aabbccddeeff")
        self.assertEqual(packet["fromId"], "aabbccddeeff")
        self.assertEqual(packet["to"], "001122334455")
        self.assertEqual(packet["decoded"]["payload"], b"Q")

    def test_direct_and_public_sends_use_meshcore_commands(self):
        interface = make_interface()
        client = cast(FakeClient, interface._client)

        direct = asyncio.run(
            interface._send_text("reply", "aabbccddeeff")
        )
        public = asyncio.run(
            interface._send_text("urgent", BROADCAST_NUM)
        )

        self.assertEqual(direct.id, "1234")
        self.assertIsNotNone(public.id)
        self.assertEqual(
            client.commands.direct,
            [(client.contacts["aabbccddeeff"], "reply")],
        )
        self.assertEqual(client.commands.channels, [(2, "urgent")])

    def test_sync_and_allow_lists_resolve_contact_key_prefixes(self):
        interface = make_interface()

        interface.bbs_nodes = ["aabbcc"]
        interface.allowed_nodes = ["aabbcc"]

        self.assertEqual(interface.bbs_nodes, ["aabbccddeeff"])
        self.assertEqual(interface.allowed_nodes, ["aabbccddeeff"])

    def test_meshcore_config_creates_serial_adapter(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "config.ini"
            config = configparser.ConfigParser()
            config["interface"] = {
                "type": "meshcore_serial",
                "port": "/dev/ttyUSB9",
                "baudrate": "57600",
                "public_channel": "3",
            }
            with config_path.open("w") as config_file:
                config.write(config_file)

            system_config = config_init.initialize_config(str(config_path))

        adapter = Mock()
        with patch.object(config_init, "MeshCoreInterface", return_value=adapter) as factory:
            result = config_init.get_interface(system_config)

        self.assertIs(result, adapter)
        factory.assert_called_once_with(
            "/dev/ttyUSB9",
            baudrate=57600,
            public_channel=3,
        )

    def test_cli_accepts_meshcore_interface_type(self):
        parser_args = argparse.Namespace(
            interface_type="meshcore_serial",
            port="/dev/ttyUSB9",
            host=None,
            mqtt_topic=None,
        )

        merged = config_init.merge_config({}, parser_args)

        self.assertEqual(merged["interface_type"], "meshcore_serial")
        self.assertEqual(merged["port"], "/dev/ttyUSB9")


if __name__ == "__main__":
    unittest.main()
