# Collect city jobs separately

Use [the operator guide](operations.md) for the installed four-host setup. The individual steps below explain the underlying pieces. The guided installers keep new worker and collector code under /opt/applyweek and preserve the previous service folders.

Server 4 runs the same collector three times. Production keeps its existing noon timer.
The new Dev and QA instances run at 12:10 and 12:20 New York time respectively.
They are independent, so a failed import in one environment does not stop the others.

1. On the reviewed checkout, run `php datasource/collect_jobs.php --preview`. This contacts NYC Open Data only.
2. Have the broker administrator provision one account per environment. Each account should have access only to its own virtual host, the required exchange and queue, and the client's temporary reply queues. Keep credentials out of Git.
3. As the service user, make `~/.config/applyweek` private (0700). Use the existing testRabbitMQ.ini.example format to create collector-dev.ini and collector-qa.ini there with mode 0600. Replace all example credentials. Use section testServer, queue testQueue and the vhosts applyweek_dev and applyweek_qa. The production configuration stays in testRabbitMQ.ini in the installed checkout. No argument means Production for compatibility.
4. Once that environment's schema and backend are ready, run `php datasource/collect_jobs.php --dev`, then repeat with --qa. These commands write jobs. Confirm the logged target, the saved count and listings in the matching website. Import the same batch twice to check for duplicates. Review any broker timeout before retrying because a lost reply can follow a successful write.
5. After review install the template service and both instance timer files in /etc/systemd/system, check their checkout path and service user, reload systemd and enable the timers with `sudo systemctl enable --now applyweek-collector@dev.timer applyweek-collector@qa.timer`. Persistent timers can catch up immediately. Use `journalctl -u applyweek-collector@qa.service -n 12` and `systemctl list-timers 'applyweek-collector*'` for evidence. Disable the two new timers with `sudo systemctl disable --now applyweek-collector@dev.timer applyweek-collector@qa.timer` to pause new imports.

The API returns up to 20 external Student or Entry-Level postings per call, sorted by update time. It is a sample of recent listings. A new arrival is measured by first collection, which is different from the city's posting date.
