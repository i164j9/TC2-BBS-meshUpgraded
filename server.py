#!/usr/bin/env python3

"""
TC²-BBS Server for Meshtastic and MeshCore by i16j4 forked from TheCommsChannel (TC²)
Date: 12/23/2026
Version: 0.2.0

Description:
TC²-BBS provides radio-accessible mail, bulletin boards, urgent public
notifications, a channel directory, node statistics, and BBS peer
synchronization backed by SQLite. A single configured transport connects
through Meshtastic serial/TCP or the experimental MeshCore Companion serial
adapter. Core Meshtastic mail and bulletin synchronization remains compatible
with upstream TC²-BBS peers, subject to the limitations documented in the
README. Retained JS8Call support is currently disabled.
"""

import logging
import time
from typing import Protocol, cast

from pubsub import pub

from command_handlers import configure_menu_items
from config_init import get_interface, init_cli_parser, initialize_config, merge_config
from db_operations import configure_database, flush_pending_sync, initialize_database

# from js8call_integration import JS8CallClient
from message_processing import on_receive
from utils import configure_messaging, configure_utf8_output, safe_print

logger = logging.getLogger(__name__)

# General logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# JS8Call logging
# js8call_logger = logging.getLogger('js8call')
# js8call_logger.setLevel(logging.DEBUG)
# js8call_handler = logging.StreamHandler()
# js8call_handler.setLevel(logging.DEBUG)
# js8call_formatter = logging.Formatter('%(asctime)s - JS8Call - %(levelname)s - %(message)s', '%Y-%m-%d %H:%M:%S')
# js8call_handler.setFormatter(js8call_formatter)
# js8call_logger.addHandler(js8call_handler)


class BBSInterface(Protocol):
    bbs_nodes: list[str]
    allowed_nodes: list[str]

    def close(self) -> None: ...


def display_banner():
    banner = """
████████╗ ██████╗██████╗       ██████╗ ██████╗ ███████╗
╚══██╔══╝██╔════╝╚════██╗      ██╔══██╗██╔══██╗██╔════╝
   ██║   ██║      █████╔╝█████╗██████╔╝██████╔╝███████╗
   ██║   ██║     ██╔═══╝ ╚════╝██╔══██╗██╔══██╗╚════██║
   ██║   ╚██████╗███████╗      ██████╔╝██████╔╝███████║
   ╚═╝    ╚═════╝╚══════╝      ╚═════╝ ╚═════╝ ╚══════╝
Meshtastic / MeshCore Version 0.2.0
https://github.com/i164j9/TC2-BBS-meshUpgraded
"""
    safe_print(banner)


def main():
    configure_utf8_output()
    display_banner()
    interface = None
    # js8call_client = None

    try:
        args = init_cli_parser()
        config_path = args.config or "config.ini"
        system_config = initialize_config(config_path)
        merge_config(system_config, args)
        configure_menu_items(system_config["config"])
        configure_messaging(
            system_config["message_max_payload_bytes"],
            system_config["message_send_delay_seconds"],
        )
        configure_database(system_config["database_path"])

        interface = cast(BBSInterface, get_interface(system_config))
        interface.bbs_nodes = system_config["bbs_nodes"]
        interface.allowed_nodes = system_config["allowed_nodes"]

        logger.info(
            f"TC²-BBS is running on {system_config['interface_type']} interface..."
        )

        initialize_database()
        flush_pending_sync(interface.bbs_nodes, interface)

        def receive_packet(packet, interface):
            on_receive(packet, interface)

        set_receive_callback = getattr(interface, "set_receive_callback", None)
        if set_receive_callback is None:
            pub.subscribe(receive_packet, system_config["mqtt_topic"])
        else:
            set_receive_callback(receive_packet)

        # js8call_client = JS8CallClient(interface, js8call_logger, config_path)
        # if js8call_client.db_conn:
        #     js8call_client.start()

        while True:
            time.sleep(1)

    except KeyboardInterrupt:
        logger.info("Shutting down the server...")
    # finally:
    #     try:
    #         if js8call_client is not None:
    #             js8call_client.close()
    #     finally:
    #         if interface is not None:
    #             interface.close()
    finally:
        if interface is not None:
            interface.close()


if __name__ == "__main__":
    main()
