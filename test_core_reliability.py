import argparse
import configparser
import importlib
import sqlite3
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import ANY, Mock, patch
from unittest.mock import call as mock_call


def create_stub_module(name, **attributes):
    module = types.ModuleType(name)
    for attribute, value in attributes.items():
        setattr(module, attribute, value)
    return module


stream_interface = create_stub_module(
    'meshtastic.stream_interface',
    StreamInterface=type('StreamInterface', (), {}),
)
serial_interface = create_stub_module(
    'meshtastic.serial_interface',
    SerialInterface=Mock(),
)
tcp_interface = create_stub_module(
    'meshtastic.tcp_interface',
    TCPInterface=Mock(),
)
meshtastic = create_stub_module(
    'meshtastic',
    BROADCAST_NUM=0xFFFFFFFF,
    stream_interface=stream_interface,
    serial_interface=serial_interface,
    tcp_interface=tcp_interface,
)
meshtastic.__path__ = []
sys.modules.setdefault('meshtastic', meshtastic)
sys.modules.setdefault('meshtastic.stream_interface', stream_interface)
sys.modules.setdefault('meshtastic.serial_interface', serial_interface)
sys.modules.setdefault('meshtastic.tcp_interface', tcp_interface)

serial_list_ports = create_stub_module(
    'serial.tools.list_ports',
    comports=list,
)
serial_tools = create_stub_module(
    'serial.tools',
    list_ports=serial_list_ports,
)
serial_tools.__path__ = []
serial = create_stub_module('serial', tools=serial_tools)
serial.__path__ = []
sys.modules.setdefault('serial', serial)
sys.modules.setdefault('serial.tools', serial_tools)
sys.modules.setdefault('serial.tools.list_ports', serial_list_ports)

pubsub = create_stub_module('pubsub', pub=Mock())
sys.modules.setdefault('pubsub', pubsub)

command_handlers = importlib.import_module('command_handlers')
config_init = importlib.import_module('config_init')
db_operations = importlib.import_module('db_operations')
message_processing = importlib.import_module('message_processing')
server = importlib.import_module('server')
utils = importlib.import_module('utils')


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
        utils.user_channels.clear()
        utils.configure_messaging()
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

    def test_file_protocol_list_probe_returns_correlated_empty_response(self):
        interface = Mock()
        interface.bbs_nodes = []

        with (
            patch.object(message_processing, 'send_message') as send_message,
            patch.object(message_processing, 'handle_help_command') as handle_help,
        ):
            message_processing.process_message(
                42, 'BBSF1 deadbeef LIST 0', interface
            )

        send_message.assert_called_once_with(
            'BBSF1 deadbeef EMPTY', 42, interface
        )
        handle_help.assert_not_called()

    def test_file_protocol_rejects_unsupported_command(self):
        interface = Mock()
        interface.bbs_nodes = []

        with patch.object(message_processing, 'send_message') as send_message:
            message_processing.process_message(
                42, 'BBSF1 deadbeef GET 1 0', interface
            )

        send_message.assert_called_once_with(
            'BBSF1 deadbeef ERR Unsupported file command', 42, interface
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

    def test_send_uses_configured_pacing_and_incoming_channel(self):
        interface = Mock()
        interface.sendText.return_value.id = 123
        interface.nodes = {}
        utils.configure_messaging(max_payload_bytes=4, send_delay_seconds=0.25)
        utils.record_user_channel(7, 2)

        with patch.object(utils.time, 'sleep') as sleep:
            utils.send_message('abcdefgh', 7, interface)

        self.assertEqual(interface.sendText.call_count, 2)
        for send_call in interface.sendText.call_args_list:
            self.assertEqual(send_call.kwargs['channelIndex'], 2)
        sleep.assert_has_calls([mock_call(0.25), mock_call(0.25)])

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

    def test_relative_database_path_resolves_from_config_directory(self):
        config_path = Path(self.temp_dir.name) / 'custom.ini'
        config_path.write_text(
            '[interface]\ntype = tcp\nhostname = 127.0.0.1\n'
            '[database]\npath = data/bbs.db\n',
            encoding='utf-8'
        )

        system_config = config_init.initialize_config(str(config_path))

        self.assertEqual(
            system_config['database_path'],
            str(Path(self.temp_dir.name) / 'data' / 'bbs.db')
        )

    def test_empty_bulletin_board_returns_to_same_board_menu(self):
        interface = Mock()
        with (
            patch.object(command_handlers, 'get_bulletins', return_value=[]),
            patch.object(command_handlers, 'send_message'),
            patch.object(command_handlers, 'update_user_state') as update_state
        ):
            command_handlers.handle_bb_steps(
                1, 'r', 2, {'board': 'General'}, interface, []
            )

        self.assertEqual(
            update_state.call_args.args[1],
            {'command': 'BULLETIN_ACTION', 'step': 2, 'board': 'General'}
        )

    def test_safe_print_replaces_unsupported_terminal_characters(self):
        class Latin1Stream:
            encoding = 'latin-1'

            def __init__(self):
                self.content = ''

            def write(self, text):
                self.content += text

            def flush(self):
                pass

        stream = Latin1Stream()
        with patch.object(utils.sys, 'stdout', stream):
            utils.safe_print('BBS 💾')

        self.assertIn('BBS ?', stream.content)

    def test_configure_utf8_output_reconfigures_stdout_and_stderr(self):
        stdout = Mock()
        stderr = Mock()
        with (
            patch.object(utils.sys, 'stdout', stdout),
            patch.object(utils.sys, 'stderr', stderr)
        ):
            utils.configure_utf8_output()

        stdout.reconfigure.assert_called_once_with(
            encoding='utf-8', errors='replace'
        )
        stderr.reconfigure.assert_called_once_with(
            encoding='utf-8', errors='replace'
        )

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

        self.assertEqual(send_message.call_args_list[0].args[0], 'Mail not found')
        self.assertIn('Mail Menu', send_message.call_args_list[1].args[0])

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
            'message_max_payload_bytes': 200,
            'message_send_delay_seconds': 2.0,
            'database_path': str(self.db_path),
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
            patch.object(server.time, 'sleep', side_effect=RuntimeError('unexpected')),
            self.assertRaisesRegex(RuntimeError, 'unexpected'),
        ):
            server.main()

        interface.close.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
