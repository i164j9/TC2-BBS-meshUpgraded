import argparse
import configparser
import os
import time
from pathlib import Path
from typing import Any

import meshtastic.serial_interface
import meshtastic.tcp_interface
import serial.tools.list_ports

from meshcore_interface import MeshCoreInterface


def init_cli_parser() -> argparse.Namespace:
    """Build the CLI parser and parse the arguments.

    Returns:
        argparse.ArgumentParser: Argparse namespace with processed CLI args
    """
    parser = argparse.ArgumentParser(
        description="TC2-BBS for Meshtastic and MeshCore"
    )
    
    parser.add_argument(
        "--config", "-c",
        action="store",
        help="System configuration file",
        default=None)
    
    parser.add_argument(
        "--interface-type", "-i",
        action="store",
        choices=['serial', 'tcp', 'meshcore_serial'],
        help="Radio interface type",
        default=None)
    
    parser.add_argument(
        "--port", "-p",
        action="store",
        help="Serial device",
        default=None)
    
    parser.add_argument(
        "--host", 
        action="store",
        help="Meshtastic TCP hostname",
        default=None)
    
    parser.add_argument(
        "--mqtt-topic", '-t', 
        action="store",
        help="In-process Meshtastic pubsub receive topic",
        default=None)
    #
    # Add extra arguments here
    #...
    
    args = parser.parse_args()
    
    return args
    
    
def merge_config(system_config:dict[str, Any], args:argparse.Namespace) -> dict[str, Any]:
    """Function merges configuration read from the config file and provided on the CLI.
    
    CLI arguments override values defined in the config file.
    system_config argument is mutated by the function.

    Args:
        system_config (dict[str, Any]): System config dict returned by initialize_config()
        args (argparse.Namespace): argparse namespace with parsed CLI args

    Returns:
        dict[str, Any]: system config dict with merged configurations
    """
    
    if args.interface_type is not None:
        system_config['interface_type'] = args.interface_type
        
    if args.port is not None:
        system_config['port'] = args.port
        
    if args.host is not None:
        system_config['hostname'] = args.host

    if args.mqtt_topic is not None:
        system_config['mqtt_topic'] = args.mqtt_topic
    
    return system_config


def initialize_config(config_file: str | None = None) -> dict[str, Any]:
    """
    Read and parse the system configuration file.

    Returns a dict with the following entries:
    config - parsed config file
    interface_type - type of the active interface
    hostname - host name for TCP interface
    port - serial port name for serial interface
    bbs_nodes - list of peer nodes to sync with

    Args:
        config_file (str, optional): Path to config file. Function reads from './config.ini' if this arg is set to None. Defaults to None.

    Returns:
        dict: System configuration as described above.
    """
    config = configparser.ConfigParser()

    if config_file is None:
        config_file = "config.ini"
    config.read(config_file)
    config_directory = Path(config_file).resolve().parent

    interface_type = config['interface']['type']
    hostname = config['interface'].get('hostname', None)
    port = config['interface'].get('port', None)

    bbs_nodes = [
        node.strip()
        for node in config.get('sync', 'bbs_nodes', fallback='').split(',')
        if node.strip()
    ]

    print(f"Configured to sync with the following BBS nodes: {bbs_nodes}")

    allowed_nodes = [
        node.strip()
        for node in config.get('allow_list', 'allowed_nodes', fallback='').split(',')
        if node.strip()
    ]

    print(f"Nodes with Urgent board permissions: {allowed_nodes}")

    configured_database_path = os.environ.get(
        'TC2_BBS_DB_PATH',
        config.get('database', 'path', fallback='bulletins.db')
    )
    database_path = Path(configured_database_path)
    if not database_path.is_absolute():
        database_path = config_directory / database_path

    return {
        'config': config,
        'interface_type': interface_type,
        'hostname': hostname,
        'port': port,
        'bbs_nodes': bbs_nodes,
        'allowed_nodes': allowed_nodes,
        'mqtt_topic': config.get(
            'interface', 'mqtt_topic', fallback='meshtastic.receive'
        ),
        'message_max_payload_bytes': config.getint(
            'messaging', 'max_payload_bytes', fallback=200
        ),
        'message_send_delay_seconds': config.getfloat(
            'messaging', 'send_delay_seconds', fallback=2.0
        ),
        'meshcore_baudrate': config.getint(
            'interface', 'baudrate', fallback=115200
        ),
        'meshcore_public_channel': config.getint(
            'interface', 'public_channel', fallback=0
        ),
        'database_path': str(database_path),
    }



def get_interface(system_config:dict[str, Any]) -> Any:
    """
    Open the configured Meshtastic or MeshCore radio interface.
    
    Meshtastic supports serial and TCP interfaces. MeshCore uses a serial
    Companion adapter that presents the interface expected by the BBS.

    Args:
        system_config (dict[str, Any]): A dict with system configuration. See description of initialize_config() for details.

    Raises:
        ValueError: Exception raised in the following cases:
                - Type of interface not provided in the system config
                - Multiple serial ports present in the system, and no port specified in the configuration
                - Serial port interface requested, but no ports found in the system
                - Hostname not provided for TCP interface

    Returns:
        Any: The configured radio adapter.
    """
    while True:
        try:
            if system_config['interface_type'] == 'serial':
                if system_config['port']:
                    return meshtastic.serial_interface.SerialInterface(system_config['port'])
                else:
                    ports = list(serial.tools.list_ports.comports())
                    if len(ports) == 1:
                        return meshtastic.serial_interface.SerialInterface(ports[0].device)
                    elif len(ports) > 1:
                        port_list = ', '.join([p.device for p in ports])
                        raise ValueError(f"Multiple serial ports detected: {port_list}. Specify one with the 'port' argument.")
                    else:
                        raise ValueError("No serial ports detected.")
            elif system_config['interface_type'] == 'tcp':
                if not system_config['hostname']:
                    raise ValueError("Hostname must be specified for TCP interface")
                return meshtastic.tcp_interface.TCPInterface(hostname=system_config['hostname'])
            elif system_config['interface_type'] == 'meshcore_serial':
                if not system_config['port']:
                    raise ValueError("Serial port must be specified for MeshCore")
                return MeshCoreInterface(
                    system_config['port'],
                    baudrate=system_config['meshcore_baudrate'],
                    public_channel=system_config['meshcore_public_channel'],
                )
            else:
                raise ValueError("Invalid interface type specified in config file")
        except PermissionError as e:
            print(f"PermissionError: {e}. Retrying in 5 seconds...")
            time.sleep(5)
