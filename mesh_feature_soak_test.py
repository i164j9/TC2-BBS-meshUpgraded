#!/usr/bin/env python3
"""Exercise TC2-BBS bulletins, public notifications, quick help, and health probes."""

import argparse
import csv
import math
import queue
import secrets
import sys
import threading
import time
from datetime import UTC, datetime
from pathlib import Path


class EventLog:
    def __init__(self, output):
        self.output = output
        self.lock = threading.Lock()
        self.writer = csv.writer(output)
        self.writer.writerow(("timestamp_utc", "event", "cycle", "elapsed_ms", "detail"))
        output.flush()

    def record(self, event: str, cycle: int = 0, elapsed_ms=None, detail: str = ""):
        timestamp = datetime.now(UTC).isoformat(timespec="seconds")
        with self.lock:
            self.writer.writerow((timestamp, event, cycle, elapsed_ms, detail))
            self.output.flush()
            print(
                f"{timestamp} {event}"
                + (f" #{cycle}" if cycle else "")
                + (f" {elapsed_ms} ms" if elapsed_ms is not None else "")
                + (f": {detail}" if detail else ""),
                flush=True,
            )


def node_number(value: str) -> int:
    try:
        result = int(value[1:], 16) if value.startswith("!") else int(value, 0)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("Use a node ID like !1234abcd") from exc
    if not 0 < result < 0xFFFFFFFF:
        raise argparse.ArgumentTypeError("Invalid node ID")
    return result


class FeatureClient:
    def __init__(
        self,
        port: str,
        node: int,
        channel: int,
        chat_channel: int,
        interval: float,
        timeout: float,
    ):
        import meshtastic.serial_interface
        from pubsub import pub

        self.direct = queue.Queue()
        self.protocol = queue.Queue()
        self.public = queue.Queue()
        self.lost = threading.Event()
        self.node = node
        self.channel = channel
        self.chat_channel = chat_channel
        self.interval = interval
        self.timeout = timeout
        self.last_sent = None
        self.pub = pub
        self.interface = None
        pub.subscribe(self.on_receive, "meshtastic.receive.text")
        pub.subscribe(self.on_lost, "meshtastic.connection.lost")
        try:
            self.interface = meshtastic.serial_interface.SerialInterface(devPath=port)
            if self.interface.myInfo is None:
                raise RuntimeError("Radio did not provide its node information")
        except BaseException:
            pub.unsubscribe(self.on_receive, "meshtastic.receive.text")
            pub.unsubscribe(self.on_lost, "meshtastic.connection.lost")
            if self.interface is not None:
                self.interface.close()
            raise

    def on_receive(self, packet, interface):
        if interface.myInfo is None or packet.get("from") != self.node:
            return
        text = packet.get("decoded", {}).get("text")
        if not isinstance(text, str):
            return
        destination = packet.get("to")
        channel = packet.get("channel", 0)
        if destination == interface.myInfo.my_node_num and channel == self.channel:
            if text.startswith("BBSF1 "):
                self.protocol.put(text)
            else:
                self.direct.put(text)
        elif destination == 0xFFFFFFFF and channel == self.chat_channel:
            self.public.put(text)

    def wait_for_public(self, complete) -> str:
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Matching public notification was not received")
            try:
                message = self.public.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("Matching public notification was not received") from exc
            if message is None:
                raise RuntimeError("Meshtastic connection lost")
            if complete(message):
                return message

    def on_lost(self, interface):
        del interface
        self.lost.set()
        self.direct.put(None)
        self.protocol.put(None)
        self.public.put(None)

    def command(self, text: str) -> str:
        return self.command_until(text, bool)

    def _send(self, text: str) -> None:
        if self.lost.is_set():
            raise RuntimeError("Meshtastic connection lost")
        if self.last_sent is not None:
            delay = max(0, self.interval - (time.monotonic() - self.last_sent))
            if self.lost.wait(delay):
                raise RuntimeError("Meshtastic connection lost")
        interface = self.interface
        if interface is None:
            raise RuntimeError("Meshtastic interface is not connected")
        interface.sendText(text, destinationId=self.node, channelIndex=self.channel)
        self.last_sent = time.monotonic()

    def command_until(self, text: str, complete) -> str:
        self._send(text)
        deadline = time.monotonic() + self.timeout
        chunks = []
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Incomplete reply to {text.split(maxsplit=1)[0]}")
            try:
                reply = self.direct.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError(f"No complete reply to {text.split(maxsplit=1)[0]}") from exc
            if reply is None:
                raise RuntimeError("Meshtastic connection lost")
            chunks.append(reply)
            response = "".join(chunks)
            if complete(response):
                return response

    def request(self, action: str) -> list[str]:
        nonce = secrets.token_hex(4)
        self._send(f"BBSF1 {nonce} {action}")
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("No matching BBS protocol reply")
            try:
                reply = self.protocol.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("No matching BBS protocol reply") from exc
            if reply is None:
                raise RuntimeError("Meshtastic connection lost")
            parts = reply.split()
            if len(parts) < 3 or parts[:2] != ["BBSF1", nonce]:
                continue
            if parts[2] == "ERR":
                raise RuntimeError("BBS: " + " ".join(parts[3:]))
            return parts[2:]

    def close(self) -> None:
        self.pub.unsubscribe(self.on_receive, "meshtastic.receive.text")
        self.pub.unsubscribe(self.on_lost, "meshtastic.connection.lost")
        if self.interface is not None:
            self.interface.close()

    def local_node_num(self) -> int:
        interface = self.interface
        if interface is None or interface.myInfo is None:
            raise RuntimeError("Radio did not provide its node information")
        return interface.myInfo.my_node_num


def run_cycle(client: FeatureClient, log: EventLog, cycle: int) -> None:
    token = secrets.token_hex(8)
    body = f"feature soak {token}"
    subject = f"soak-{token}"
    board = "Urgent"

    log.record("post_start", cycle, detail=f"board={board}, subject={subject}")
    reply = client.command(f"PB,,{board},,{subject},,{body}")
    expected_post_reply = f"Your bulletin '{subject}' has been posted to {board}."
    if reply != expected_post_reply:
        raise ValueError(f"Unexpected post reply: {reply}")
    log.record("post_created", cycle, detail=f"subject={subject}")

    public_reply = client.wait_for_public(
        lambda message: (
            message.startswith("💥NEW URGENT BULLETIN💥")
            and f"Title: {subject}" in message
        )
    )
    if f"Title: {subject}" not in public_reply:
        raise ValueError(f"Unexpected public notification: {public_reply}")
    log.record("public_notification_ok", cycle, detail=f"subject={subject}")

    log.record("post_ok", cycle, detail=f"subject={subject}")

    help_reply = client.command("Q")
    if "QUICK COMMANDS" not in help_reply or "PB,, - Post Bulletin" not in help_reply:
        raise ValueError(f"Unexpected quick-command reply: {help_reply}")
    log.record("quick_help_ok", cycle)

    if client.request("LIST 0") != ["EMPTY"]:
        raise ValueError("Unexpected BBS health probe response")
    log.record("probe_ok", cycle)


def run_soak(client: FeatureClient, log: EventLog, duration: float, interval: float) -> int:
    deadline = time.monotonic() + duration
    cycles = 0
    completed = 0
    status = 0
    try:
        while time.monotonic() < deadline:
            if client.lost.is_set():
                raise RuntimeError("Meshtastic connection lost")
            cycles += 1
            started = time.monotonic()
            log.record("cycle_start", cycles)
            run_cycle(client, log, cycles)
            completed += 1
            log.record("cycle_ok", cycles, round((time.monotonic() - started) * 1000))
            remaining = deadline - time.monotonic()
            if remaining > 0 and client.lost.wait(min(interval, remaining)):
                raise RuntimeError("Meshtastic connection lost")
    except KeyboardInterrupt:
        log.record("interrupted", cycles, detail="Stopped by operator.")
        status = 130
    except (TimeoutError, OSError, RuntimeError, ValueError) as exc:
        log.record("cycle_error", cycles, detail=str(exc))
        status = 1
    log.record("summary", detail=f"started_cycles={cycles}, completed_cycles={completed}")
    return status if status else (0 if completed else 1)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", required=True, help="Local Meshtastic serial device")
    parser.add_argument("--node", required=True, type=node_number, help="BBS node ID, e.g. !1234abcd")
    parser.add_argument("--channel", type=int, default=0, help="Direct message channel")
    parser.add_argument(
        "--chat-channel",
        type=int,
        default=0,
        help="Channel where urgent-bulletin notifications are broadcast",
    )
    parser.add_argument("--duration-hours", type=float, default=24)
    parser.add_argument("--interval-seconds", type=float, default=60,
                        help="Wait between completed cycles (default: 60)")
    parser.add_argument("--send-interval-seconds", type=float, default=10,
                        help="Minimum spacing between client transmissions (default: 10)")
    parser.add_argument("--timeout-seconds", type=float, default=120,
                        help="Maximum wait for each response")
    parser.add_argument("--output", type=Path, help="New CSV file; existing files are not overwritten")
    args = parser.parse_args()
    if (not 0 <= args.channel <= 7 or not 0 <= args.chat_channel <= 7
            or any(not math.isfinite(value) or value <= 0
                   for value in (args.duration_hours, args.interval_seconds,
                                 args.send_interval_seconds, args.timeout_seconds))
            or not math.isfinite(args.duration_hours * 3600)
            or any(value > threading.TIMEOUT_MAX for value in
                   (args.interval_seconds, args.send_interval_seconds, args.timeout_seconds))):
        parser.error("Channels must be 0-7 and timing values must be finite and positive")
    output = args.output or Path(
        "bbs-feature-soak-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + ".csv"
    )
    try:
        stream = output.expanduser().open("x", encoding="utf-8", newline="")
    except OSError as exc:
        print(f"Cannot write test log {output}: {exc}", file=sys.stderr)
        return 1
    with stream:
        log = EventLog(stream)
        log.record("start", detail=f"port={args.port}, server=!{args.node:08x}, "
                   f"channel={args.channel}, chat_channel={args.chat_channel}")
        print("WARNING: Each cycle creates an Urgent bulletin and public notification. "
              "It is not automatically deleted.", flush=True)
        print(f"Writing results to {output}", flush=True)
        try:
            client = FeatureClient(
                args.port,
                args.node,
                args.channel,
                args.chat_channel,
                args.send_interval_seconds,
                args.timeout_seconds,
            )
        except (OSError, RuntimeError, ImportError, ValueError) as exc:
            log.record("startup_error", detail=str(exc))
            return 1
        close_failed = False
        try:
            log.record("connected", detail=f"local=!{client.local_node_num():08x}")
            status = run_soak(client, log, args.duration_hours * 3600, args.interval_seconds)
        finally:
            try:
                client.close()
            except (OSError, RuntimeError, ValueError) as exc:
                log.record("close_error", detail=str(exc))
                close_failed = True
        return 1 if close_failed and status == 0 else status


if __name__ == "__main__":
    sys.exit(main())
