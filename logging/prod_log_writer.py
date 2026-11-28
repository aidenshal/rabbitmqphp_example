import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pika

password_file = Path.home() / ".config/applyweek/prod-logreader.password"
log_file = Path("/var/log/applyweek/prod/events.jsonl")


def record_event(channel, delivery, properties, body):
    received_at = datetime.now(timezone.utc).isoformat()
    try:
        event = json.loads(body)
        if not isinstance(event, dict) or event.get("environment") != "prod":
            raise ValueError("Unexpected event format or environment")
        record = {"environment": "prod", "received_at": received_at}
        for field in ("event", "source_host", "timestamp"):
            value = event.get(field)
            if not isinstance(value, str) or not 0 < len(value) <= 256:
                raise ValueError("Missing or invalid event field")
            record[field] = value
    except (ValueError, UnicodeDecodeError):
        record = {
            "environment": "prod",
            "event": "invalid_log_message",
            "received_at": received_at,
        }

    with log_file.open("a", encoding="utf-8") as output:
        output.write(json.dumps(record) + "\n")
        output.flush()
        os.fsync(output.fileno())
    channel.basic_ack(delivery_tag=delivery.delivery_tag)


credentials = pika.PlainCredentials(
    "applyweek_prod_logreader", password_file.read_text()
)
connection = pika.BlockingConnection(pika.ConnectionParameters(
    host="127.0.0.1", virtual_host="testhost", credentials=credentials
))
channel = connection.channel()
channel.basic_qos(prefetch_count=1)
channel.basic_consume(queue="applyweek.errors", on_message_callback=record_event,
                      auto_ack=False)
channel.start_consuming()
