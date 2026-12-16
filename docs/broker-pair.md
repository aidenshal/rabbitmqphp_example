# Broker and worker standby rehearsal

Run on Server 1 as an ordinary user in the reviewed checkout. The exercise needs PHP with AMQP, Python 3, Erlang and RabbitMQ, the same packages used by the snapshot exercise. It creates its own two loopback brokers, private users, queues, workers and logs. It leaves the installed broker and all three application environments alone.

```bash
cd ~/git/applyweek-rollout
python3 -B tests/broker_pair_lab.py --run
```

Each broker has a PHP worker ready to respond. The client uses ApplyWeek’s RabbitMQ library and sends each pair a fresh random value. A matching reply shows that the request reached a worker and came back. A listening port alone cannot confirm that.

1. Show two healthy pairs. New read requests go to one.
2. The lab stops the first pair. The router pauses after one missed reply. A second miss allows the healthy partner to answer new requests.
3. A fresh broker and worker take the first role. They stay on standby until the second pair fails. Show the new read going back through one.
4. When neither answers, the router stops sending requests. The lab removes its private data.

**How to explain it** — “Both teams are ready. I check that each team can answer a new question. If the active team stops answering twice, the next question goes to the other team. I never resend a job update automatically, because the first team could have processed it before losing the reply.”

**Limits** — This is a one-host rehearsal with independent queues and synthetic read-only requests. It demonstrates choosing a healthy broker and worker for new requests. It leaves queue replication, recovery of in-flight messages, database failover and physical host loss untested. The installed Production application still has one broker. Use the [standby guide](standby.md) to explain the separate web and database demonstrations.
