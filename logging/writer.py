"""On the broker, validate each event before acknowledging its delivery."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import uuid

HOSTS = {"dev": "applyweek_dev", "qa": "applyweek_qa", "prod": "testhost"}


def normalize(body, env):
    record = {"environment": env, "received_at": datetime.now(timezone.utc).isoformat()}
    try:
        raw = json.loads(body)
        if not isinstance(raw, dict) or raw.get("environment") != env:
            raise ValueError()
        # Older publishers didn't include an ID.
        event_id = raw.get("event_id", uuid.uuid4().hex)
        if not re.fullmatch("[a-f0-9]{32}", event_id):
            raise ValueError()
        if not re.fullmatch("[a-z_]{3,60}", raw.get("event", "")):
            raise ValueError()
        if not re.fullmatch("[A-Za-z0-9_.-]{1,128}", raw.get("source_host", "")):
            raise ValueError()
        timestamp = datetime.fromisoformat(raw["timestamp"])
        if timestamp.tzinfo is None:
            raise ValueError()
        record.update(event_id=event_id, event=raw["event"],
                      timestamp=timestamp.isoformat(), source_host=raw["source_host"])
    except (KeyError, TypeError, ValueError, UnicodeError, RecursionError):
        record.update(event_id=uuid.uuid4().hex, event="invalid_log_message")
    return record


def run(env):
    import pika
    target = Path("/var/log/applyweek") / env / "events.jsonl"
    password = Path.home() / f".config/applyweek/{env}-logreader.password"
    auth = pika.PlainCredentials(f"applyweek_{env}_logreader", password.read_text().rstrip("\r\n"))
    connection = pika.BlockingConnection(pika.ConnectionParameters(
        host="127.0.0.1", virtual_host=HOSTS[env], credentials=auth
    ))

    def record(channel, delivery, properties, body):
        with target.open("a", encoding="utf-8") as output:
            output.write(json.dumps(normalize(body, env)) + "\n")
            output.flush()
            os.fsync(output.fileno())
        channel.basic_ack(delivery_tag=delivery.delivery_tag)

    channel = connection.channel()
    channel.basic_qos(prefetch_count=1)
    channel.basic_consume(queue="applyweek.errors", on_message_callback=record, auto_ack=False)
    channel.start_consuming()
