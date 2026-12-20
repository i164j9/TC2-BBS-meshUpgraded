import configparser
import json
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


meshtastic = types.ModuleType('meshtastic')
setattr(meshtastic, 'BROADCAST_NUM', 0xFFFFFFFF)
sys.modules.setdefault('meshtastic', meshtastic)

command_handlers = types.ModuleType('command_handlers')
setattr(command_handlers, 'handle_help_command', lambda *_args: None)
sys.modules.setdefault('command_handlers', command_handlers)

utils = types.ModuleType('utils')
setattr(utils, 'send_message', lambda *_args: None)
setattr(utils, 'update_user_state', lambda *_args: None)
sys.modules.setdefault('utils', utils)

import js8call_integration


class JS8CallIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_file = Path(self.temp_dir.name) / 'custom-js8call.db'
        self.config_file = Path(self.temp_dir.name) / 'config.ini'
        config = configparser.ConfigParser()
        config['js8call'] = {
            'host': '127.0.0.1',
            'port': '2442',
            'db_file': str(self.db_file),
            'js8groups': '@GROUP',
            'js8urgent': '@URGENT',
            'store_messages': 'true',
        }
        with self.config_file.open('w') as config_handle:
            config.write(config_handle)
        self.config_patch = patch.object(js8call_integration, 'config_file', str(self.config_file))
        self.config_patch.start()
        self.client = js8call_integration.JS8CallClient(object())

    def tearDown(self):
        self.client.close()
        self.config_patch.stop()
        self.temp_dir.cleanup()

    def fetch_rows(self, table):
        with closing(sqlite3.connect(self.db_file)) as conn:
            return conn.execute(f"SELECT sender, message FROM {table}").fetchall()

    def test_process_stores_station_group_and_urgent_messages(self):
        with patch.object(js8call_integration, 'send_message') as send_message:
            self.client.process({
                'type': 'RX.DIRECTED',
                'value': 'K1ABC K2DEF station message',
            })
            self.client.process({
                'type': 'RX.DIRECTED',
                'value': 'K1ABC @GROUP group message',
            })
            self.client.process({
                'type': 'RX.DIRECTED',
                'value': 'K1ABC @URGENT urgent message',
            })

        self.assertEqual(self.fetch_rows('messages'), [('K1ABC', 'station message')])
        self.assertEqual(self.fetch_rows('groups'), [('K1ABC', 'group message')])
        self.assertEqual(self.fetch_rows('urgent'), [('K1ABC', 'urgent message')])
        send_message.assert_called_once()

    def test_process_received_data_handles_partial_and_multiple_messages(self):
        first = json.dumps({
            'type': 'RX.DIRECTED',
            'value': 'K1ABC K2DEF first',
        })
        second = json.dumps({
            'type': 'RX.DIRECTED',
            'value': 'K3ABC K4DEF second',
        })

        self.client.process_received_data(first[:10])
        self.assertEqual(self.fetch_rows('messages'), [])

        self.client.process_received_data(first[10:] + '\n' + second + '\n')
        self.assertEqual(
            self.fetch_rows('messages'),
            [('K1ABC', 'first'), ('K3ABC', 'second')]
        )

    def test_menu_reads_configured_database(self):
        self.client.insert_message('messages', 'K1ABC', 'K2DEF', 'configured database')

        with patch.object(js8call_integration, 'send_message') as send_message:
            js8call_integration.handle_station_messages_command(123, object())

        self.assertIn('configured database', send_message.call_args_list[0].args[0])

    def test_start_runs_connection_loop_in_background(self):
        release_connection = threading.Event()
        with patch.object(self.client, 'connect', side_effect=release_connection.wait):
            self.client.start()
            thread = self.client.thread
            if thread is None:
                self.fail('JS8Call connection thread was not created')
            self.assertTrue(thread.is_alive())
            release_connection.set()
            thread.join(timeout=1)

        self.assertFalse(thread.is_alive())


if __name__ == '__main__':
    unittest.main()
