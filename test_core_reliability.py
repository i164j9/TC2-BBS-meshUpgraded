import argparse
import configparser
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch


meshtastic = types.ModuleType('meshtastic')
meshtastic.__path__ = []
setattr(meshtastic, 'BROADCAST_NUM', 0xFFFFFFFF)
sys.modules.setdefault('meshtastic', meshtastic)

stream_interface = types.ModuleType('meshtastic.stream_interface')
setattr(stream_interface, 'StreamInterface', type('StreamInterface', (), {}))
serial_interface = types.ModuleType('meshtastic.serial_interface')
setattr(serial_interface, 'SerialInterface', Mock())
tcp_interface = types.ModuleType('meshtastic.tcp_interface')
setattr(tcp_interface, 'TCPInterface', Mock())
setattr(meshtastic, 'stream_interface', stream_interface)
setattr(meshtastic, 'serial_interface', serial_interface)
setattr(meshtastic, 'tcp_interface', tcp_interface)
sys.modules.setdefault('meshtastic.stream_interface', stream_interface)
sys.modules.setdefault('meshtastic.serial_interface', serial_interface)
sys.modules.setdefault('meshtastic.tcp_interface', tcp_interface)

serial = types.ModuleType('serial')
serial.__path__ = []
serial_tools = types.ModuleType('serial.tools')
serial_tools.__path__ = []
serial_list_ports = types.ModuleType('serial.tools.list_ports')
setattr(serial_list_ports, 'comports', lambda: [])
setattr(serial_tools, 'list_ports', serial_list_ports)
setattr(serial, 'tools', serial_tools)
sys.modules.setdefault('serial', serial)
sys.modules.setdefault('serial.tools', serial_tools)
sys.modules.setdefault('serial.tools.list_ports', serial_list_ports)

pubsub = types.ModuleType('pubsub')
setattr(pubsub, 'pub', Mock())
sys.modules.setdefault('pubsub', pubsub)

import command_handlers
import config_init
import db_operations
import message_processing
import server
import utils


class CoreReliabilityTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / 'bulletins.db'
        self.connection = sqlite3.connect(self.db_path)
        db_operations.thread_local.connection = self.connection
        db_operations.initialize_database()

    def tearDown(self):
        self.connection.close()
        if hasattr(db_operations.thread_local, 'connection'):
            del db_operations.thread_local.connection
        utils.user_states.clear()
        self.temp_dir.cleanup()

    def test_sync_insert_is_idempotent(self):
        interface = Mock()
        db_operations.add_bulletin(
            'General', 'N0CALL', 'Subject', 'Content', [], interface,
            unique_id='bulletin-id'
        )
        db_operations.add_bulletin(
            'General', 'N0CALL', 'Subject', 'Content', [], interface,
            unique_id='bulletin-id'
        )
        db_operations.add_mail(
            'sender', 'N0CALL', 'recipient', 'Subject', 'Content', [], interface,
            unique_id='mail-id'
        )
        db_operations.add_mail(
            'sender', 'N0CALL', 'recipient', 'Subject', 'Content', [], interface,
            unique_id='mail-id'
        )

        bulletin_count = self.connection.execute("SELECT COUNT(*) FROM bulletins").fetchone()[0]
        mail_count = self.connection.execute("SELECT COUNT(*) FROM mail").fetchone()[0]
        self.assertEqual(bulletin_count, 1)
        self.assertEqual(mail_count, 1)

    def test_delete_mail_requires_matching_recipient(self):
        db_operations.add_mail(
            'sender', 'N0CALL', 'recipient', 'Subject', 'Content', [], Mock(),
            unique_id='mail-id'
        )

        deleted = db_operations.delete_mail('mail-id', 'intruder', [], Mock())
        self.assertFalse(deleted)
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM mail").fetchone()[0], 1)

        deleted = db_operations.delete_mail('mail-id', 'recipient', [], Mock())
        self.assertTrue(deleted)
        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM mail").fetchone()[0], 0)

    def test_delete_bulletin_uses_unique_id(self):
        db_operations.add_bulletin(
            'General', 'N0CALL', 'Subject', 'Content', [], Mock(),
            unique_id='bulletin-id'
        )

        db_operations.delete_bulletin('bulletin-id', [], Mock())

        self.assertEqual(self.connection.execute("SELECT COUNT(*) FROM bulletins").fetchone()[0], 0)

    def test_sync_parser_preserves_pipe_characters(self):
        interface = Mock()
        with patch.object(message_processing, 'add_bulletin') as add_bulletin:
            message_processing.process_message(
                1,
                'BULLETIN|General|N0CALL|Subject|content|with|pipes|bulletin-id',
                interface,
                is_sync_message=True
            )

        add_bulletin.assert_called_once_with(
            'General', 'N0CALL', 'Subject', 'content|with|pipes', [], interface,
            unique_id='bulletin-id'
        )

    def test_channel_quick_command_uses_documented_separator(self):
        interface = Mock()
        interface.bbs_nodes = ['!peer']
        with (
            patch.object(command_handlers, 'add_channel') as add_channel,
            patch.object(command_handlers, 'send_message')
        ):
            command_handlers.handle_post_channel_command(
                1, 'CHP,,Field Net,,https://example.test/channel', interface
            )

        add_channel.assert_called_once_with(
            'Field Net', 'https://example.test/channel', ['!peer'], interface
        )

    def test_utf8_chunks_respect_byte_limit(self):
        chunks = utils.split_message_by_utf8_bytes('😀' * 101, 200)

        self.assertEqual(''.join(chunks), '😀' * 101)
        self.assertTrue(all(len(chunk.encode('utf-8')) <= 200 for chunk in chunks))

    def test_user_state_is_copied_and_expires(self):
        state = {'command': 'MAIL', 'content': []}
        with patch.object(utils.time, 'monotonic', return_value=100):
            utils.update_user_state(1, state)
        state['content'].append('external mutation')

        with patch.object(utils.time, 'monotonic', return_value=101):
            stored_state = utils.get_user_state(1)
        self.assertEqual(stored_state, {'command': 'MAIL', 'content': []})

        with patch.object(
            utils.time, 'monotonic',
            return_value=100 + utils.USER_STATE_TTL_SECONDS + 1
        ):
            self.assertIsNone(utils.get_user_state(1))

    def test_mqtt_cli_override_and_menu_config(self):
        system_config = {'mqtt_topic': 'configured.topic'}
        args = argparse.Namespace(
            interface_type=None,
            port=None,
            host=None,
            mqtt_topic='cli.topic'
        )
        config_init.merge_config(system_config, args)
        self.assertEqual(system_config['mqtt_topic'], 'cli.topic')

        config = configparser.ConfigParser()
        config['menu'] = {
            'main_menu_items': 'Q,X',
            'bbs_menu_items': 'M,X',
            'utilities_menu_items': 'S,X',
        }
        command_handlers.configure_menu_items(config)
        self.assertEqual(command_handlers.main_menu_items, ['Q', 'X'])

    def test_pending_admin_deletion_is_flushed(self):
        self.connection.execute(
            "INSERT INTO pending_sync (message_type, unique_id) VALUES (?, ?)",
            ('DELETE_BULLETIN', 'bulletin-id')
        )
        self.connection.commit()

        with patch.object(db_operations, 'send_delete_bulletin_to_bbs_nodes') as send_delete:
            db_operations.flush_pending_sync(['!peer'], Mock())

        send_delete.assert_called_once_with('bulletin-id', ['!peer'], ANY)
        pending_count = self.connection.execute("SELECT COUNT(*) FROM pending_sync").fetchone()[0]
        self.assertEqual(pending_count, 0)

    def test_invalid_mail_selection_does_not_escape_handler(self):
        with (
            patch.object(command_handlers, 'send_message') as send_message,
            patch.object(command_handlers, 'update_user_state')
        ):
            command_handlers.handle_mail_steps(
                1, 'not-a-number', 2, {}, Mock(), []
            )

        send_message.assert_called_once_with('Mail not found', 1, ANY)

    def test_send_failure_is_logged_without_masking_original_error(self):
        interface = Mock()
        interface.sendText.side_effect = RuntimeError('radio unavailable')

        with (
            patch.object(utils.time, 'sleep'),
            patch.object(utils.logging, 'exception') as log_exception
        ):
            utils.send_message('test', 1, interface)

        log_exception.assert_called_once_with('Reply send failed')

    def test_server_closes_resources_after_unexpected_failure(self):
        interface = Mock()
        js8call_client = Mock()
        js8call_client.db_conn = None
        config = configparser.ConfigParser()
        config['menu'] = {}
        system_config = {
            'config': config,
            'interface_type': 'tcp',
            'hostname': '127.0.0.1',
            'port': None,
            'bbs_nodes': [],
            'allowed_nodes': [],
            'mqtt_topic': 'test.topic',
        }
        args = argparse.Namespace(
            config='custom.ini',
            interface_type=None,
            port=None,
            host=None,
            mqtt_topic=None,
        )

        with (
            patch.object(server, 'display_banner'),
            patch.object(server, 'init_cli_parser', return_value=args),
            patch.object(server, 'initialize_config', return_value=system_config),
            patch.object(server, 'merge_config'),
            patch.object(server, 'configure_menu_items'),
            patch.object(server, 'get_interface', return_value=interface),
            patch.object(server, 'initialize_database'),
            patch.object(server, 'flush_pending_sync'),
            patch.object(server, 'JS8CallClient', return_value=js8call_client),
            patch.object(server.time, 'sleep', side_effect=RuntimeError('unexpected'))
        ):
            with self.assertRaisesRegex(RuntimeError, 'unexpected'):
                server.main()

        js8call_client.close.assert_called_once_with()
        interface.close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
