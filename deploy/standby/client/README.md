# Private Production request client

[The client](rabbitMQLib.inc) is opt-in for the Production website and Production collector. Deploy a separate copy beside each role's private `client.json`. The existing PHP request code can load the client by symlink. Leave Dev, QA and the backend's listener on their own libraries. The class implements `send_request`, including the named `throwOnError` option.

## Configuration

The application passes its original INI path and section `testServer`. The client confirms a Production environment before making a connection. Server 4's private origin can use the [placeholder](testRabbitMQ.ini.example), which has no real credentials. Keep the Production collector's existing private INI for its own preflight and error logging. For both roles the new client reads actual connection credentials from a separate, regular JSON file held outside the web root. Protect it with owner and service group access only, for example mode 0640.

| Field | Value |
| --- | --- |
| `user` | `aw_web` for the website or `aw_collector` for the collector |
| `password` | The matching private account password |
| `worker_public` | The worker's 32-byte sodium box public key in lowercase hexadecimal |

The three Production broker addresses are on the Tailscale network. The client opens port 5678 in virtual host `applyweek_live`. Deploy the exchange, binding and quorum queue before enabling clients. The only queue declared by this code is a private temporary reply queue. The request goes to `applyweek.topic` with routing key `jobs`. Its existing binding delivers to `applyweek.requests`.

## What travels in a message

1. PHP generates a random 16-byte identifier and a fresh reply key pair. The encrypted request contains the identifier as 32 lowercase hex digits, Unix time in seconds, temporary destination, reply public key in hex and the original application request. Field names are `id`, `issued`, `reply_to`, `reply_key` and `request`.
2. Sodium seals this JSON for the worker. The transmitted JSON contains `v` equal to 1 and `sealed` containing base64 ciphertext. The broker still sees routing information. The AMQP properties carry the same ID as `message_id` and `correlation_id`, the callback name as `reply_to`, and the authenticated account as `user_id`.
3. The worker must check matching metadata, message age and the [broker-validated user ID](https://www.rabbitmq.com/docs/validated-user-id). Deny missing identities and cross-role writes. A public key alone cannot identify the sender. The reply uses the same envelope format. Its encrypted JSON contains `id` and `response`. The client checks both IDs, decrypts the reply, acknowledges the valid message and closes the connection.
4. A client can try another broker before publishing. Once publishing begins, a lost connection can leave a write outcome uncertain. The client never automatically repeats that write. Use a read to check current state before a manual retry. Redelivery by the broker requires independent duplicate protection in the worker.

## Offline check

Run `php -n deploy/standby/client/test_client.php` with sodium available. It uses in-memory AMQP doubles, temporary fixture keys and invented data. It checks the envelope, reply validation, role restrictions and single publication. It makes no live network requests.

## Isolated installation and readiness

[install.py](install.py) takes absolute paths to the private JSON files produced by [new-keys.php](../new-keys.php). Use copies owned by root or the machine's operator with mode 0600 or 0400. Stage [probe.php](../worker/probe.php) in its sibling directory. Run the appropriate command from the staged project.

```bash
# Server 1
sudo /usr/bin/python3 -IB deploy/standby/client/install.py install /private/path/aw_web.json

# Server 4
sudo /usr/bin/python3 -IB deploy/standby/client/install.py install /private/path/aw_web.json /private/path/aw_collector.json
```

The installer checks the PHP modules and syntax under each OS identity, then stages root-owned files outside the web root. The server keeps its original route. Repeating the same installation verifies matching files. A different existing file needs review before replacement.

| Host | OS account | Directory under /etc/applyweek-ha |
| --- | --- | --- |
| Server 1 | www-data | client |
| Server 4 | applyweek-web4 | client |
| Server 4 | aiden | collector |

While the [worker](../worker/README.md) is answering readiness requests, use the following check on each host. It sends one encrypted `planner_ready` per local role. The command drops root privileges before PHP runs. Add `web` or `collector` after `probe` to check one role.

```bash
sudo /usr/bin/python3 -IB deploy/standby/client/install.py probe
```

A restricted service can run `/usr/bin/php /etc/applyweek-ha/client/probe.php /etc/applyweek-ha/client` directly. For the collector, change both occurrences of `client` to `collector`. A pass confirms the separate client, queue and worker path to the planner. It leaves live web traffic and collection unchanged.

Run `python3 -IB deploy/standby/client/test_install.py` for offline permission and identity checks.
