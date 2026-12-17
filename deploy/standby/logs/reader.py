"""S3 reader for the separate Production error queue. No publishing or routing."""
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import socket
import sys


QUEUE = "applyweek.errors"
HOST = "100.95.194.75"
JOURNAL = Path("/var/log/applyweek-standby-logs/events.jsonl")
EVENTS = {
    "registration_duplicate", "backend_unavailable", "collector_failed",
    "login_failed", "register_failed", "validate_session_failed", "logout_failed",
    "get_jobs_failed", "update_planner_failed", "import_jobs_failed",
}


def evidence(body):
    # Only retain known fields. Never copy raw broker data or exception messages.
    stamp = datetime.now(timezone.utc).isoformat()
    record = {"environment": "prod", "received_at": stamp, "event": "invalid_log_message"}
    if len(body) > 4096:
        return record
    try:
        data = json.loads(body)
        if (isinstance(data, dict) and data["environment"] == "prod"
                and data["event"] in EVENTS
                and re.fullmatch(r"it490server[234]?", data["source_host"])
                and re.fullmatch(r"[a-f0-9]{32}", data["event_id"])):
            original = datetime.fromisoformat(data["timestamp"])
            if original.tzinfo is not None:
                record.update(event=data["event"], event_id=data["event_id"],
                              timestamp=original.isoformat(), source_host=data["source_host"])
    except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
        pass
    return record


def record(channel, delivery, properties, body):
    # Write before acknowledgement. A repeated event_id can identify a redelivery.
    line = json.dumps(evidence(body)) + "\n"
    with JOURNAL.open("a", encoding="utf-8") as output:
        output.write(line)
        output.flush()
        os.fsync(output.fileno())
    channel.basic_ack(delivery_tag=delivery.delivery_tag)


def serve(channel, mode):
    # Passive inspection only asks about an existing queue. It cannot create one.
    info = channel.queue_declare(queue=QUEUE, passive=True).method
    if mode == "--check":
        print("PASS aw_logs passive access on applyweek_live. Ready", info.message_count,
              "consumers", info.consumer_count, "No messages read.")
        return
    if mode != "--consume" or info.consumer_count != 0:
        raise RuntimeError("Check mode and existing consumer count")
    channel.basic_qos(prefetch_count=1)
    channel.basic_consume(queue=QUEUE, on_message_callback=record, auto_ack=False)
    print("Private Production error reader started.", flush=True)
    channel.start_consuming()


def main(mode):
    import pika
    if socket.gethostname().split(".")[0] != "it490server3":
        raise RuntimeError("Requires Server 3")
    credential = Path(os.environ["CREDENTIALS_DIRECTORY"]) / "aw_logs.json"
    data = json.loads(credential.read_bytes())
    if data["user"] != "aw_logs" or not re.fullmatch("[0-9a-f]{64}", data["password"]):
        raise RuntimeError("Check credentials")
    connection = pika.BlockingConnection(pika.ConnectionParameters(
        host=HOST, port=5678, virtual_host="applyweek_live",
        credentials=pika.PlainCredentials("aw_logs", data["password"]),
        socket_timeout=4, stack_timeout=9, heartbeat=20, blocked_connection_timeout=10,
    ))
    try:
        serve(connection.channel(), mode)
    finally:
        if connection.is_open:
            connection.close()


if __name__ == "__main__":
    if sys.argv[1:] not in (["--check"], ["--consume"]):
        sys.exit("Choose --check or --consume explicitly.")
    logging.disable(logging.CRITICAL)
    try:
        main(sys.argv[1])
    except Exception as error:
        sys.exit("STOP private error reader. Check broker, credentials and journal. " +
                 type(error).__name__)
