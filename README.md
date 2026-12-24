# TC²-BBS

TC²-BBS is a radio-accessible bulletin board system for Meshtastic and
MeshCore companion radios. It provides direct-message menus, mail, bulletin
boards, a channel directory, node statistics, synchronized BBS peers, and
public urgent-bulletin notifications.

One radio transport is selected at startup:

- Meshtastic over USB serial
- Meshtastic over TCP
- MeshCore Companion over USB serial

The transports are alternatives; a single server process does not open
Meshtastic and MeshCore simultaneously.

## Upstream compatibility

> **Limited compatibility:** This version can communicate with the upstream
> [TheCommsChannel/TC2-BBS-mesh](https://github.com/TheCommsChannel/TC2-BBS-mesh)
> when both servers use Meshtastic and each server lists the other's node ID in
> `[sync] bbs_nodes`. Ordinary bulletin and mail synchronization retain the
> upstream wire formats.

Mixed-version operation has these limitations:

- An upstream Meshtastic-only server cannot communicate with this server while
  this server is using `meshcore_serial`; TC²-BBS does not bridge transports.
- Cross-version bulletin deletion is not reliable because the versions use
  different identifier semantics.
- Channel-directory synchronization is not reliable between these versions.
- Synchronized records that exceed one radio message may fail because the
  upstream peer protocol does not reassemble chunks.
- JS8Call is retained but disabled in this version and therefore does not
  interoperate unless its lifecycle and menu routing are re-enabled.

Back up `bulletins.db` before upgrading an existing installation. Existing
upstream configuration and core database tables can be loaded by this version,
but Docker installations require a manual configuration/database volume
migration.

## Requirements

- Python 3.10 or newer
- A radio configured for one of the supported transports
- Permission to access the selected serial device, when using USB

The following Python packages are required and are installed from
[`requirements.txt`](requirements.txt):

| Package | Purpose |
| --- | --- |
| `meshtastic` | Meshtastic serial/TCP transport and shared packet constants |
| `meshcore` | MeshCore Companion serial transport; this sets the Python 3.10 minimum |
| `pypubsub` | In-process Meshtastic receive-event delivery |

All three packages are currently installed for every deployment because the
server loads both transport adapters before selecting the configured
interface. An external MQTT broker or MQTT client package is not required.
JS8Call has no additional Python package dependency, but its retained adapter
is currently disabled.

Transport-specific requirements:

- **Meshtastic serial:** a supported Meshtastic radio and an accessible USB
  serial device.
- **Meshtastic TCP:** a supported network-connected Meshtastic radio and its
  reachable hostname or IP address.
- **MeshCore serial:** a radio flashed with MeshCore Companion firmware and an
  accessible USB serial device. This path remains unverified on physical
  hardware.
- **Linux USB:** the user must have serial-device permission, commonly through
  the `dialout` group or an appropriate udev rule.

## Installation

```sh
git clone https://github.com/i164j9/TC2-BBS-meshUpgraded.git
cd TC2-BBS-mesh
python3 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
cp example_config.ini config.ini
```

On Windows, activate the environment with:

```bat
venv\Scripts\activate
```

Edit `config.ini` before starting the server. Relative database paths are
resolved relative to the configuration file, not the shell's current working
directory.

## Radio configuration

### Meshtastic USB serial

```ini
[interface]
type = serial
port = /dev/ttyUSB0
```

Windows serial ports use names such as `COM3`. If `port` is omitted, TC²-BBS
automatically uses the device only when exactly one serial port is detected.
Configure the radio as a **Client** or **Router Client**; other roles have been
reported to stop responding after initially working.

### Meshtastic TCP

```ini
[interface]
type = tcp
hostname = 192.168.1.100
```

Meshtastic TCP is intended for network-connected ESP32 devices and is not
available on every hardware platform.

### MeshCore Companion USB serial

Flash a radio with MeshCore **Companion** firmware, connect it over USB, and
configure:

> **Experimental:** The MeshCore interface has unit-test coverage but has not
> yet been tested with physical MeshCore companion hardware. Treat it as
> unverified until direct messaging, public-channel notifications, contact
> discovery, and BBS synchronization have been exercised on real radios.

```ini
[interface]
type = meshcore_serial
port = /dev/ttyUSB0
baudrate = 115200
public_channel = 0
```

The MeshCore adapter supports:

- Direct-message BBS menus and quick commands
- Replies to known contacts and valid public-key prefixes
- Urgent-bulletin notifications on the configured public channel
- BBS synchronization using MeshCore public keys
- Contact-backed names, node lists, and statistics

For synchronization and the urgent-board allow list, use the contact's full
MeshCore public key. The contact should exist on the companion radio:

```ini
[sync]
bbs_nodes = aabbccddeeff001122...

[allow_list]
allowed_nodes = aabbccddeeff001122...
```

## Application configuration

Start from [`example_config.ini`](example_config.ini). The principal settings
are:

### Message size and pacing

```ini
[messaging]
max_payload_bytes = 200
send_delay_seconds = 2.0
```

Replies are split on UTF-8 character boundaries. `max_payload_bytes` must be
between 1 and 228. `send_delay_seconds` controls the delay after each outgoing
chunk. Replies to Meshtastic users are sent on the channel where that user most
recently contacted the BBS; channel information expires after one hour.

### Database

```ini
[database]
path = bulletins.db
```

The database contains mail, bulletins, channels, and pending synchronization
deletions. The `TC2_BBS_DB_PATH` environment variable overrides this setting,
which is useful for containers.

### BBS synchronization

```ini
[sync]
bbs_nodes = !f53f4abc,!f3abc123
```

Use Meshtastic node IDs for Meshtastic transports or MeshCore public keys for
MeshCore. New mail, bulletins, channels, and deletion records are sent to these
peers. Pending deletions are flushed when the server starts.

### Urgent-board access

```ini
[allow_list]
allowed_nodes = !f53f4abc,!f3abc123
```

When `allowed_nodes` is empty or the section is omitted, any node can post to
the Urgent board. Each new Urgent bulletin also generates a public broadcast.

### Menus

The `[menu]` section controls which implemented items are displayed. Current
default menus are:

- Main: Quick Commands, BBS, Utilities, Exit
- BBS: Mail, Bulletins, Channel Directory, Exit
- Utilities: Statistics, Fortune, Wall of Shame, Exit

## Running TC²-BBS

```sh
source venv/bin/activate
python server.py --config config.ini
```

The server can also be launched from VS Code with the **Debug TC2-BBS**
configuration in [`.vscode/launch.json`](.vscode/launch.json). It uses the
workspace virtual environment and passes the workspace `config.ini`.

### Command-line options

```text
usage: server.py [-h] [--config CONFIG]
                 [--interface-type {serial,tcp,meshcore_serial}]
                 [--port PORT] [--host HOST] [--mqtt-topic MQTT_TOPIC]

options:
  --config, -c CONFIG
                        configuration file
  --interface-type, -i {serial,tcp,meshcore_serial}
                        radio interface type
  --port, -p PORT       serial device
  --host HOST           Meshtastic TCP hostname
  --mqtt-topic, -t MQTT_TOPIC
                        in-process Meshtastic pubsub receive topic
```

Command-line values override their configuration-file equivalents.

### About `mqtt_topic`

Despite its historical name, `mqtt_topic` is **not** an external MQTT broker
connection. It is the topic name on the in-process `pypubsub` event bus used by
the Meshtastic Python library; its default is `meshtastic.receive`.

TC²-BBS does not currently implement MQTT broker authentication, network topic
subscriptions, retained-message handling, or raw MQTT payload translation.
MeshCore bypasses `pypubsub` and registers its receive callback directly.

## Using the BBS

Send a direct message to the connected BBS radio. Any ordinary message opens
or continues the menu associated with that sender.

Quick commands include:

| Command | Purpose |
| --- | --- |
| `SM,,short_name,,subject,,message` | Send mail |
| `CM` | Check mail |
| `PB,,board_name,,subject,,content` | Post a bulletin |
| `CB,,board_name` | List a bulletin board |
| `CHP,,channel_name,,url` | Add a channel-directory entry |
| `CHL` | List channel-directory entries |

Bulletin boards are General, Info, News, and Urgent. Posting an Urgent
bulletin broadcasts a notification containing the title and instructions to
use `CB,,Urgent`.

## Health-probe protocol

TC²-BBS implements the minimal correlated probe used by the soak client:

```text
BBSF1 <8-lowercase-hex-nonce> LIST <offset>
```

The current response is:

```text
BBSF1 <nonce> EMPTY
```

Other `BBSF1` file commands receive a correlated `ERR` response. This is a
health protocol only; file upload/download is not implemented.

## Feature soak test

[`mesh_feature_soak_test.py`](mesh_feature_soak_test.py) exercises the current
Meshtastic BBS behavior end to end:

1. Posts a uniquely named Urgent bulletin.
2. Verifies the direct confirmation.
3. Verifies the matching public notification.
4. Requests quick-command help.
5. Runs a correlated `BBSF1 LIST 0` health probe.
6. Writes timestamped results to a new CSV file.

Example:

```sh
python mesh_feature_soak_test.py \
  --port /dev/ttyUSB1 \
  --node '!1234abcd' \
  --channel 0 \
  --chat-channel 0 \
  --duration-hours 24 \
  --output bbs-feature-soak.csv
```

Keep the node ID in single quotes so shells do not interpret `!` as history
expansion.

The client radio must be separate from the radio owned by the BBS process.
Each cycle creates a persistent Urgent bulletin and does not delete it.

## Docker

The Docker image is built from the local checkout, runs as the unprivileged
`mesh` user, and persists configuration and database data in separate named
volumes.

```sh
docker compose -f docker/docker-compose.yaml up -d --build
docker compose -f docker/docker-compose.yaml logs -f
```

The entrypoint creates `config.ini` and `fortunes.txt` in the configuration
volume on first startup without overwriting later edits.

Environment variables:

| Variable | Purpose | Default |
| --- | --- | --- |
| `BBS_INTERFACE_TYPE` | `serial`, `tcp`, or `meshcore_serial` | `serial` |
| `BBS_SERIAL_DEVICE` | Host and container serial-device path | `/dev/ttyUSB0` |
| `MESHTASTIC_TCP_HOST` | Meshtastic TCP hostname | unset |
| `TC2_BBS_DB_PATH` | Database path in the container | `/home/mesh/bbs/data/bulletins.db` |

Example MeshCore launch:

```sh
BBS_INTERFACE_TYPE=meshcore_serial \
BBS_SERIAL_DEVICE=/dev/ttyUSB0 \
docker compose -f docker/docker-compose.yaml up -d --build
```

To copy out, edit, and restore the generated configuration:

```sh
docker compose -f docker/docker-compose.yaml cp \
  tc2-bbs-mesh:/home/mesh/bbs/config/config.ini ./config.ini
# Edit ./config.ini
docker compose -f docker/docker-compose.yaml cp \
  ./config.ini tc2-bbs-mesh:/home/mesh/bbs/config/config.ini
docker compose -f docker/docker-compose.yaml restart
```

Legacy `MESHTASTIC_INTERFACE_TYPE` and `MESHTASTIC_SERIAL_PORT` entrypoint
variables remain accepted when the corresponding `BBS_*` variable is unset.

## Optional systemd service

Direct execution is the normal development setup; systemd is optional.
[`mesh-bbs.service`](mesh-bbs.service) is a template whose `User`,
`WorkingDirectory`, and `ExecStart` values must be changed for the installation
location:

```sh
sudo cp mesh-bbs.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now mesh-bbs.service
sudo systemctl status mesh-bbs.service
journalctl -u mesh-bbs.service -f
```

The service enables UTF-8 output so menu symbols are handled consistently.

## JS8Call status

JS8Call support is **currently disabled in the running BBS**:

- `server.py` does not start `JS8CallClient`.
- `message_processing.py` does not register JS8Call menu/state handlers.
- The default BBS menu does not include the `J` entry.

The dormant adapter, database handling, tests, sample settings, and Docker
override are intentionally retained while the feature's future is evaluated.
They do not make JS8Call active. Do not expect `[js8call]` settings or
`docker/docker-compose.js8call.yaml` to establish a live integration without
re-enabling the server lifecycle and message routes.

## Database administration

Run the interactive database utility from the same directory/configuration
used by the server:

```sh
python db_admin.py
```

It honors `[database] path` and the `TC2_BBS_DB_PATH` environment override.

## Tests and checks

The repository uses the standard-library `unittest` runner:

```sh
python -m unittest discover -q
```

Focused MeshCore tests are in
[`test_meshcore_interface.py`](test_meshcore_interface.py); core reliability
and protocol tests are in [`test_core_reliability.py`](test_core_reliability.py).

## Acknowledgements

- [Meshtastic](https://github.com/meshtastic)
- [MeshCore](https://github.com/i164j9/MeshCore)
- [JS8Call](https://js8call.com/) for the retained dormant integration
- [pdxlocations Meshtastic Python examples](https://github.com/pdxlocations/Meshtastic-Python-Examples)

## License

GNU General Public License v3.0
