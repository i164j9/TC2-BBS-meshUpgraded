import asyncio
import logging
import threading
import time
from types import SimpleNamespace

from meshtastic import BROADCAST_NUM

logger = logging.getLogger(__name__)


class MeshCoreInterface:
    def __init__(self, port, baudrate=115200, public_channel=0):
        self.port = port
        self.baudrate = baudrate
        self.public_channel = public_channel
        self._bbs_nodes = []
        self._allowed_nodes = []
        self.nodes = {}
        self.myInfo = SimpleNamespace(my_node_num=None)
        self._client = None
        self._event_type = None
        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(
            target=self._run,
            name="meshcore-interface",
            daemon=True,
        )
        self._ready = threading.Event()
        self._startup_error = None
        self._receive_callback = None
        self._thread.start()
        if not self._ready.wait(30):
            raise TimeoutError("Timed out connecting to the MeshCore companion.")
        if self._startup_error is not None:
            raise ConnectionError(
                f"Unable to connect to the MeshCore companion: {self._startup_error}"
            ) from self._startup_error

    def _run(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._connect())
        except (ConnectionError, ImportError, OSError, RuntimeError, TimeoutError, ValueError) as error:
            self._startup_error = error
            if self._client is not None:
                self._loop.run_until_complete(self._client.disconnect())
            self._ready.set()
            self._loop.close()
            return

        self._ready.set()
        self._loop.run_forever()
        self._loop.close()

    async def _connect(self):
        from meshcore import EventType, MeshCore

        client = await MeshCore.create_serial(
            self.port,
            self.baudrate,
            auto_reconnect=True,
        )
        if client is None:
            raise ConnectionError("MeshCore did not respond on the configured serial port.")

        self._client = client
        self._event_type = EventType
        contacts = await client.commands.get_contacts()
        if contacts.type == EventType.ERROR:
            raise ConnectionError(f"Unable to read MeshCore contacts: {contacts.payload}")
        self._refresh_nodes()
        client.subscribe(EventType.CONTACT_MSG_RECV, self._on_contact_message)
        client.subscribe(EventType.CONTACTS, self._on_contacts)
        client.subscribe(EventType.NEW_CONTACT, self._on_contacts)
        await client.start_auto_message_fetching()

    def _refresh_nodes(self):
        client = self._client
        if client is None:
            return

        self_info = client.self_info
        local_key = self_info.get("public_key", "meshcore-local")
        self.myInfo.my_node_num = local_key

        nodes = {}
        for contact in client.contacts.values():
            public_key = contact.get("public_key")
            if not public_key:
                continue
            name = contact.get("adv_name") or public_key[:12]
            nodes[public_key] = {
                "num": public_key,
                "lastHeard": contact.get("last_advert"),
                "user": {
                    "shortName": name[:4],
                    "longName": name,
                    "hwModel": "MeshCore",
                    "role": str(contact.get("type", "Unknown")),
                },
            }
        self.nodes = nodes

    def _on_contacts(self, event):
        self._loop.create_task(self._refresh_nodes_after_event(event))

    async def _refresh_nodes_after_event(self, event):
        del event
        await asyncio.sleep(0)
        self._refresh_nodes()

    def _on_contact_message(self, event):
        self._loop.create_task(self._handle_contact_message(event))

    async def _handle_contact_message(self, event):
        client = self._client
        if client is None:
            return

        payload = event.payload
        message = payload.get("text")
        prefix = payload.get("pubkey_prefix")
        if not isinstance(message, str) or not prefix:
            logger.warning("Ignoring malformed MeshCore contact message: %r", payload)
            return

        contact = client.get_contact_by_key_prefix(prefix)
        sender_id = str(contact.get("public_key") or prefix) if contact else prefix
        if contact and sender_id not in self.nodes:
            self._refresh_nodes()
        elif contact is None and sender_id not in self.nodes:
            self.nodes[sender_id] = {
                "num": sender_id,
                "lastHeard": int(time.time()),
                "user": {
                    "shortName": sender_id[:4],
                    "longName": sender_id,
                    "hwModel": "MeshCore",
                    "role": "Unknown",
                },
            }

        callback = self._receive_callback
        if callback is None:
            return

        packet = {
            "from": sender_id,
            "fromId": sender_id,
            "to": self.myInfo.my_node_num,
            "channel": 0,
            "decoded": {
                "portnum": "TEXT_MESSAGE_APP",
                "payload": message.encode("utf-8"),
                "text": message,
            },
        }
        await asyncio.to_thread(callback, packet, self)

    def set_receive_callback(self, callback):
        self._receive_callback = callback

    def sendText(self, text, destinationId, channelIndex=None, **_kwargs):
        del _kwargs
        coroutine = self._send_text(text, destinationId, channelIndex)
        return asyncio.run_coroutine_threadsafe(coroutine, self._loop).result()

    async def _send_text(self, text, destination_id, channel_index=None):
        client = self._client
        event_type = self._event_type
        if client is None or event_type is None:
            raise RuntimeError("MeshCore interface is not connected.")

        if destination_id == BROADCAST_NUM:
            channel = self.public_channel if channel_index is None else channel_index
            result = await client.commands.send_chan_msg(channel, text)
        else:
            contact = client.get_contact_by_key_prefix(str(destination_id).lstrip("!"))
            destination = contact or str(destination_id).lstrip("!")
            result = await client.commands.send_msg(destination, text)

        if result.type == event_type.ERROR:
            raise RuntimeError(f"MeshCore send failed: {result.payload}")

        payload = result.payload if isinstance(result.payload, dict) else {}
        message_id = payload.get("expected_ack", int(time.time() * 1000))
        if isinstance(message_id, bytes):
            message_id = message_id.hex()
        return SimpleNamespace(id=message_id)

    def _canonicalize_nodes(self, node_ids):
        client = self._client
        if client is None:
            return list(node_ids)
        canonical = []
        for node_id in node_ids:
            contact = client.get_contact_by_key_prefix(str(node_id).lstrip("!"))
            canonical.append(contact.get("public_key") if contact else node_id)
        return canonical

    @property
    def bbs_nodes(self):
        return self._bbs_nodes

    @bbs_nodes.setter
    def bbs_nodes(self, node_ids):
        self._bbs_nodes = self._canonicalize_nodes(node_ids)

    @property
    def allowed_nodes(self):
        return self._allowed_nodes

    @allowed_nodes.setter
    def allowed_nodes(self, node_ids):
        self._allowed_nodes = self._canonicalize_nodes(node_ids)

    def close(self):
        if not self._thread.is_alive():
            return

        async def disconnect():
            if self._client is not None:
                await self._client.stop_auto_message_fetching()
                await self._client.disconnect()

        future = asyncio.run_coroutine_threadsafe(disconnect(), self._loop)
        try:
            future.result(timeout=10)
        finally:
            self._loop.call_soon_threadsafe(self._loop.stop)
            self._thread.join(timeout=10)
