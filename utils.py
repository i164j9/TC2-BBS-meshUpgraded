import logging
import threading
import time
from copy import deepcopy

USER_STATE_TTL_SECONDS = 3600
user_states = {}
user_states_lock = threading.Lock()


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
    max_payload_size = 200
    for chunk in split_message_by_utf8_bytes(message, max_payload_size):
        try:
            d = interface.sendText(
                text=chunk,
                destinationId=destination,
                wantAck=True,
                wantResponse=False
            )
            destid = get_node_id_from_num(destination, interface)
            chunk = chunk.replace('\n', '\\n')
            logging.info(f"Sending message to user '{get_node_short_name(destid, interface)}' ({destid}) with sendID {d.id}: \"{chunk}\"")
        except Exception:
            logging.exception("Reply send failed")

        time.sleep(2)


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
