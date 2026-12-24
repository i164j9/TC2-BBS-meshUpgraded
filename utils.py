import logging
import sys
import threading
import time
from copy import deepcopy

USER_STATE_TTL_SECONDS = 3600
MAX_MESHTASTIC_PAYLOAD_BYTES = 228
message_max_payload_bytes = 220
message_send_delay_seconds = 0.5
user_states = {}
user_channels = {}
user_states_lock = threading.Lock()


def configure_utf8_output():
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, 'reconfigure', None)
        if reconfigure is None:
            continue
        try:
            reconfigure(encoding='utf-8', errors='replace')
        except (OSError, ValueError) as error:
            logging.warning("Unable to configure UTF-8 output: %s", error)


def safe_print(message='', **kwargs):
    encoding = getattr(sys.stdout, 'encoding', None) or 'utf-8'
    safe_message = str(message).encode(encoding, errors='replace').decode(encoding)
    print(safe_message, **kwargs)


def configure_messaging(max_payload_bytes=200, send_delay_seconds=2.0):
    if not 1 <= max_payload_bytes <= MAX_MESHTASTIC_PAYLOAD_BYTES:
        raise ValueError(
            f"Message payload size must be between 1 and {MAX_MESHTASTIC_PAYLOAD_BYTES} bytes."
        )
    if send_delay_seconds < 0:
        raise ValueError("Message send delay cannot be negative.")

    global message_max_payload_bytes, message_send_delay_seconds
    message_max_payload_bytes = max_payload_bytes
    message_send_delay_seconds = send_delay_seconds


def update_user_state(user_id, state):
    with user_states_lock:
        if state is None:
            user_states.pop(user_id, None)
        else:
            user_states[user_id] = (deepcopy(state), time.monotonic())


def get_user_state(user_id):
    with user_states_lock:
        entry = user_states.get(user_id)
        if entry is None:
            return None

        state, updated_at = entry
        if time.monotonic() - updated_at > USER_STATE_TTL_SECONDS:
            user_states.pop(user_id, None)
            return None
        return deepcopy(state)


def record_user_channel(user_id, channel_index):
    if channel_index is None:
        return
    with user_states_lock:
        user_channels[user_id] = (channel_index, time.monotonic())


def get_user_channel(user_id):
    with user_states_lock:
        entry = user_channels.get(user_id)
        if entry is None:
            return None

        channel_index, updated_at = entry
        if time.monotonic() - updated_at > USER_STATE_TTL_SECONDS:
            user_channels.pop(user_id, None)
            return None
        return channel_index


def split_message_by_utf8_bytes(message, max_payload_size):
    chunks = []
    current_chunk = []
    current_size = 0

    for character in message:
        character_size = len(character.encode('utf-8'))
        if character_size > max_payload_size:
            raise ValueError("A character exceeds the maximum Meshtastic payload size.")
        if current_chunk and current_size + character_size > max_payload_size:
            chunks.append(''.join(current_chunk))
            current_chunk = []
            current_size = 0
        current_chunk.append(character)
        current_size += character_size

    if current_chunk or not message:
        chunks.append(''.join(current_chunk))
    return chunks


def send_message(message, destination, interface):
    channel_index = get_user_channel(destination)
    for chunk in split_message_by_utf8_bytes(message, message_max_payload_bytes):
        try:
            send_options = {
                'text': chunk,
                'destinationId': destination,
                'wantAck': True,
                'wantResponse': False,
            }
            if channel_index is not None:
                send_options['channelIndex'] = channel_index

            d = interface.sendText(
                **send_options
            )
            destid = get_node_id_from_num(destination, interface)
            chunk = chunk.replace('\n', '\\n')
            logging.info(f"Sending message to user '{get_node_short_name(destid, interface)}' ({destid}) with sendID {d.id}: \"{chunk}\"")
        except Exception:
            logging.exception("Reply send failed")

        time.sleep(message_send_delay_seconds)


def get_node_info(interface, short_name):
    nodes = [{'num': node_id, 'shortName': node['user']['shortName'], 'longName': node['user']['longName']}
             for node_id, node in interface.nodes.items()
             if node['user']['shortName'].lower() == short_name]
    return nodes


def get_node_id_from_num(node_num, interface):
    for node_id, node in interface.nodes.items():
        if node['num'] == node_num:
            return node_id
    return None


def get_node_short_name(node_id, interface):
    node_info = interface.nodes.get(node_id)
    if node_info:
        return node_info['user']['shortName']
    return None


def send_bulletin_to_bbs_nodes(board, sender_short_name, subject, content, unique_id, bbs_nodes, interface):
    message = f"BULLETIN|{board}|{sender_short_name}|{subject}|{content}|{unique_id}"
    for node_id in bbs_nodes:
        send_message(message, node_id, interface)


def send_mail_to_bbs_nodes(sender_id, sender_short_name, recipient_id, subject, content, unique_id, bbs_nodes,
                           interface):
    message = f"MAIL|{sender_id}|{sender_short_name}|{recipient_id}|{subject}|{content}|{unique_id}"
    logging.info(f"SERVER SYNC: Syncing new mail message {subject} sent from {sender_short_name} to other BBS systems.")
    for node_id in bbs_nodes:
        send_message(message, node_id, interface)


def send_delete_bulletin_to_bbs_nodes(unique_id, bbs_nodes, interface):
    message = f"DELETE_BULLETIN|{unique_id}"
    for node_id in bbs_nodes:
        send_message(message, node_id, interface)


def send_delete_mail_to_bbs_nodes(unique_id, bbs_nodes, interface):
    message = f"DELETE_MAIL|{unique_id}"
    logging.info(f"SERVER SYNC: Sending delete mail sync message with unique_id: {unique_id}")
    for node_id in bbs_nodes:
        send_message(message, node_id, interface)


def send_channel_to_bbs_nodes(name, url, bbs_nodes, interface):
    message = f"CHANNEL|{name}|{url}"
    for node_id in bbs_nodes:
        send_message(message, node_id, interface)
