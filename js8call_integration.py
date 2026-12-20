from socket import socket, AF_INET, SOCK_STREAM
import codecs
import json
import time
import sqlite3
import configparser
import logging
import threading
from contextlib import closing

from meshtastic import BROADCAST_NUM

from command_handlers import handle_help_command
from utils import send_message, update_user_state

config_file = 'config.ini'
MESSAGE_TABLES = {
    'messages': 'receiver',
    'groups': 'groupname',
    'urgent': 'groupname',
}

def from_message(content):
    try:
        return json.loads(content)
    except ValueError:
        return {}

def to_message(typ, value='', params=None):
    if params is None:
        params = {}
    return json.dumps({'type': typ, 'value': value, 'params': params})


class JS8CallClient:
    def __init__(self, interface, logger=None, config_path=None):
        self.logger = logger or logging.getLogger('js8call')
        self.logger.setLevel(logging.INFO)
        self.logger.propagate = False

        self.config = configparser.ConfigParser()
        self.config.read(config_path or config_file)

        self.server = (
            self.config.get('js8call', 'host', fallback=None),
            self.config.getint('js8call', 'port', fallback=None)
        )
        self.db_file = self.config.get('js8call', 'db_file', fallback=None)
        self.js8groups = self.config.get('js8call', 'js8groups', fallback='').split(',')
        self.store_messages = self.config.getboolean('js8call', 'store_messages', fallback=True)
        self.js8urgent = self.config.get('js8call', 'js8urgent', fallback='').split(',')
        self.js8groups = [group.strip() for group in self.js8groups if group.strip()]
        self.js8urgent = [group.strip() for group in self.js8urgent if group.strip()]

        self.connected = False
        self.sock = None
        self.db_conn = None
        self.thread = None
        self.receive_buffer = ''
        self.interface = interface

        if self.db_file:
            self.db_conn = sqlite3.connect(self.db_file, check_same_thread=False)
            self.create_tables()
        else:
            self.logger.info("JS8Call configuration not found. Skipping JS8Call integration.")

    def create_tables(self):
        if not self.db_conn:
            return

        with self.db_conn:
            self.db_conn.execute('''
                CREATE TABLE IF NOT EXISTS messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT,
                    receiver TEXT,
                    message TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            self.db_conn.execute('''
                CREATE TABLE IF NOT EXISTS groups (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT,
                    groupname TEXT,
                    message TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
            self.db_conn.execute('''
                CREATE TABLE IF NOT EXISTS urgent (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sender TEXT,
                    groupname TEXT,
                    message TEXT,
                    timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
                )
            ''')
        self.logger.info("Database tables created or verified.")

    def insert_message(self, table, sender, recipient, message):
        """
        Inserts a message into the specified table in the database.

        This method saves a message along with its sender and receiver or group name into the specified table.
        If the database connection is not available, it logs an error message.

        Parameters:
        -----------
        table : str
            The name of the table where the message should be inserted. It can be 'messages', 'groups', or 'urgent'.
        
        sender : str
            The meshtastic node identifier of the sender who issued the command
        
        recipient : str
            The identifier of the receiver of the message or the group name.
        
        message : str
            The content of the message.

        Example Usage:
        --------------
        client.insert_message('messages', sender='CALLSIGN1', receiver_or_group='CALLSIGN2', message='This is a message.')
        client.insert_message('groups', sender='CALLSIGN1', receiver_or_group='GroupName', message='This is a group message.')
        client.insert_message('urgent', sender='CALLSIGN1', receiver_or_group='UrgentGroupName', message='This is an urgent message.')
        """

        if not self.db_conn:
            self.logger.error("Database connection is not available.")
            return

        recipient_column = MESSAGE_TABLES.get(table)
        if recipient_column is None:
            raise ValueError(f"Unsupported JS8Call message table: {table}")

        try:
            with self.db_conn:
                self.db_conn.execute(f'''
                    INSERT INTO {table} (sender, {recipient_column}, message)
                    VALUES (?, ?, ?)
                ''', (sender, recipient, message))
        except sqlite3.Error as e:
            self.logger.error(f"Failed to insert message into {table} table: {e}")

    def process(self, message):
        typ = message.get('type', '')
        value = message.get('value', '')
        params = message.get('params', {})

        if not typ:
            return

        rx_types = [
            'RX.ACTIVITY', 'RX.DIRECTED', 'RX.SPOT', 'RX.CALL_ACTIVITY',
            'RX.CALL_SELECTED', 'RX.DIRECTED_ME', 'RX.ECHO', 'RX.DIRECTED_GROUP',
            'RX.META', 'RX.MSG', 'RX.PING', 'RX.PONG', 'RX.STREAM'
        ]

        if typ not in rx_types:
            return

        if typ == 'RX.DIRECTED' and value:
            parts = value.split(' ')
            if len(parts) < 3:
                self.logger.warning(f"Unexpected message format: {value}")
                return

            sender = parts[0]
            receiver = parts[1]
            msg = ' '.join(parts[2:]).strip()

            self.logger.info(f"Received JS8Call message: {sender} to {receiver} - {msg}")

            if receiver in self.js8urgent:
                self.insert_message('urgent', sender, receiver, msg)
                notification_message = f"💥 URGENT JS8Call Message Received 💥\nFrom: {sender}\nCheck BBS for message"
                send_message(notification_message, BROADCAST_NUM, self.interface)
            elif receiver in self.js8groups:
                self.insert_message('groups', sender, receiver, msg)
            elif self.store_messages:
                self.insert_message('messages', sender, receiver, msg)
        else:
            pass

    def send(self, *args, **kwargs):
        if self.sock is None:
            raise ConnectionError("JS8Call socket is not connected.")

        params = kwargs.get('params', {})
        if '_ID' not in params:
            params['_ID'] = '{}'.format(int(time.time() * 1000))
            kwargs['params'] = params
        message = to_message(*args, **kwargs)
        self.sock.send((message + '\n').encode('utf-8'))  # Convert to bytes

    def process_received_data(self, content):
        self.receive_buffer += content
        while '\n' in self.receive_buffer:
            raw_message, self.receive_buffer = self.receive_buffer.split('\n', 1)
            raw_message = raw_message.strip()
            if not raw_message:
                continue

            try:
                message = json.loads(raw_message)
            except ValueError:
                self.logger.warning("Received invalid JSON from JS8Call: %s", raw_message)
                continue

            if message:
                self.process(message)

    def start(self):
        if self.thread and self.thread.is_alive():
            return
        if not self.server[0] or not self.server[1]:
            self.logger.info("JS8Call server configuration not found. Skipping JS8Call connection.")
            return

        self.thread = threading.Thread(target=self.connect, name='js8call-client', daemon=True)
        self.thread.start()

    def connect(self):
        if not self.server[0] or not self.server[1]:
            self.logger.info("JS8Call server configuration not found. Skipping JS8Call connection.")
            return

        self.logger.info(f"Connecting to {self.server}")
        self.sock = socket(AF_INET, SOCK_STREAM)
        try:
            self.sock.connect(self.server)
            self.connected = True
            self.send("STATION.GET_STATUS")
            decoder = codecs.getincrementaldecoder('utf-8')()

            while self.connected:
                data = self.sock.recv(65500)
                if not data:
                    self.logger.info("JS8Call server closed the connection.")
                    break

                content = decoder.decode(data)
                self.process_received_data(content)
        except ConnectionRefusedError:
            self.logger.error(f"Connection to JS8Call server {self.server} refused.")
        except OSError as error:
            if self.connected:
                self.logger.error(f"JS8Call connection failed: {error}")
        finally:
            self.connected = False
            if self.sock is not None:
                self.sock.close()
                self.sock = None

    def close(self):
        self.connected = False
        if self.sock is not None:
            try:
                self.sock.shutdown(2)
            except OSError:
                pass
        if self.thread and self.thread is not threading.current_thread():
            self.thread.join(timeout=5)
        if self.db_conn is not None:
            self.db_conn.close()
            self.db_conn = None


def handle_js8call_command(sender_id, interface):
    response = "JS8Call Menu:\n[G]roup Messages\n[S]tation Messages\n[U]rgent Messages\nE[X]IT"
    send_message(response, sender_id, interface)
    update_user_state(sender_id, {'command': 'JS8CALL_MENU', 'step': 1})


def handle_js8call_steps(sender_id, message, step, interface, state):
    message = message.lower().strip()
    if len(message) == 2 and message[1] == 'x':
        message = message[0]

    if step == 1:
        choice = message
        if choice == 'x':
            handle_help_command(sender_id, interface, 'bbs')
            return
        elif choice == 'g':
            handle_group_messages_command(sender_id, interface)
        elif choice == 's':
            handle_station_messages_command(sender_id, interface)
        elif choice == 'u':
            handle_urgent_messages_command(sender_id, interface)
        else:
            send_message("Invalid option. Please choose again.", sender_id, interface)
            handle_js8call_command(sender_id, interface)


def get_js8call_db_file():
    config = configparser.ConfigParser()
    config.read(config_file)
    return config.get('js8call', 'db_file', fallback='js8call.db')


def fetch_js8call_rows(query, parameters=()):
    with closing(sqlite3.connect(get_js8call_db_file())) as conn:
        with conn:
            return conn.execute(query, parameters).fetchall()



def handle_group_messages_command(sender_id, interface):
    groups = fetch_js8call_rows("SELECT DISTINCT groupname FROM groups")
    if groups:
        response = "Group Messages Menu:\n" + "\n".join([f"[{i}] {group[0]}" for i, group in enumerate(groups)])
        send_message(response, sender_id, interface)
        update_user_state(sender_id, {'command': 'GROUP_MESSAGES', 'step': 1, 'groups': groups})
    else:
        send_message("No group messages available.", sender_id, interface)
        handle_js8call_command(sender_id, interface)

def handle_station_messages_command(sender_id, interface):
    messages = fetch_js8call_rows("SELECT sender, receiver, message, timestamp FROM messages")
    if messages:
        response = "Station Messages:\n" + "\n".join([f"[{i+1}] {msg[0]} -> {msg[1]}: {msg[2]} ({msg[3]})" for i, msg in enumerate(messages)])
        send_message(response, sender_id, interface)
    else:
        send_message("No station messages available.", sender_id, interface)
    handle_js8call_command(sender_id, interface)

def handle_urgent_messages_command(sender_id, interface):
    messages = fetch_js8call_rows("SELECT sender, groupname, message, timestamp FROM urgent")
    if messages:
        response = "Urgent Messages:\n" + "\n".join([f"[{i+1}] {msg[0]} -> {msg[1]}: {msg[2]} ({msg[3]})" for i, msg in enumerate(messages)])
        send_message(response, sender_id, interface)
    else:
        send_message("No urgent messages available.", sender_id, interface)
    handle_js8call_command(sender_id, interface)

def handle_group_message_selection(sender_id, message, step, state, interface):
    groups = state['groups']
    try:
        group_index = int(message)
        if group_index < 0 or group_index >= len(groups):
            raise IndexError
        groupname = groups[group_index][0]

        messages = fetch_js8call_rows(
            "SELECT sender, message, timestamp FROM groups WHERE groupname=?",
            (groupname,)
        )

        if messages:
            response = f"Messages for group {groupname}:\n" + "\n".join([f"[{i+1}] {msg[0]}: {msg[1]} ({msg[2]})" for i, msg in enumerate(messages)])
            send_message(response, sender_id, interface)
        else:
            send_message(f"No messages for group {groupname}.", sender_id, interface)
    except (IndexError, ValueError):
        send_message("Invalid group selection. Please choose again.", sender_id, interface)
        handle_group_messages_command(sender_id, interface)

    handle_js8call_command(sender_id, interface)