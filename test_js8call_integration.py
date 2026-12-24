import configparser
import importlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch


def create_stub_module(name, **attributes):
    module = types.ModuleType(name)
    for attribute, value in attributes.items():
        setattr(module, attribute, value)
    return module


def no_op(*args):
    del args


meshtastic = create_stub_module('meshtastic', BROADCAST_NUM=0xFFFFFFFF)
sys.modules.setdefault('meshtastic', meshtastic)

command_handlers = create_stub_module(
    'command_handlers',
    handle_help_command=no_op,
)
sys.modules.setdefault('command_handlers', command_handlers)

utils = create_stub_module(
    'utils',
    send_message=no_op,
    update_user_state=no_op,
)
sys.modules.setdefault('utils', utils)

js8call_integration = importlib.import_module('js8call_integration')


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
        queries = {
            'messages': "SELECT sender, message FROM messages",
            'groups': "SELECT sender, message FROM groups",
            'urgent': "SELECT sender, message FROM urgent",
        }
        if table not in queries:
            raise ValueError(f"Unsupported table: {table}")
        with closing(sqlite3.connect(self.db_file)) as conn:
            return conn.execute(queries[table]).fetchall()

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

    def test_process_parses_live_js8_directed_format_and_api_params(self):
        with patch.object(js8call_integration, 'send_message'):
            self.client.process({
                'type': 'RX.DIRECTED',
                'value': '9A3SWO: to @GROUP - HEARTBEAT ♢',
                'params': {},
            })
            self.client.process({
                'type': 'RX.DIRECTED_GROUP',
                'value': 'raw value that should not control routing',
                'params': {
                    'FROM': 'K1ABC',
                    'TO': '@URGENT',
                    'TEXT': 'priority traffic',
                },
            })

        self.assertEqual(self.fetch_rows('groups'), [('9A3SWO', 'HEARTBEAT ♢')])
        self.assertEqual(self.fetch_rows('urgent'), [('K1ABC', 'priority traffic')])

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

    def test_environment_overrides_js8call_configuration(self):
        environment_db = Path(self.temp_dir.name) / 'environment-js8call.db'
        environment = {
            'JS8CALL_HOST': '127.0.0.1',
            'JS8CALL_PORT': '2443',
            'JS8CALL_DB_FILE': str(environment_db),
            'JS8CALL_GROUPS': '@ENV1,@ENV2',
            'JS8CALL_URGENT_GROUPS': '@ALERT',
            'JS8CALL_STORE_MESSAGES': 'false',
        }

        with patch.dict(os.environ, environment):
            client = js8call_integration.JS8CallClient(
                object(), config_path=str(self.config_file)
            )
            try:
                self.assertEqual(client.server, ('127.0.0.1', 2443))
                self.assertEqual(client.db_file, str(environment_db))
                self.assertEqual(client.js8groups, ['@ENV1', '@ENV2'])
                self.assertEqual(client.js8urgent, ['@ALERT'])
                self.assertFalse(client.store_messages)
                self.assertEqual(
                    js8call_integration.get_js8call_db_file(),
                    str(environment_db)
                )
            finally:
                client.close()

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
