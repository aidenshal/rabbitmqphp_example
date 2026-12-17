# A one-time Production copy on Server 3

**Scope.** This is an encrypted snapshot. It contains the five Production tables as they appeared during one consistent database read. Server 3 has no active database connection to Server 2 after the import. A later change to an account, session or job stays on the original system. The existing same-host replica and the Production website are unchanged.

## How to explain it in a demo

“I took a consistent copy of the Production tables. I encrypted them for the receiving machine, loaded the copy in an isolated MySQL instance and compared every field to the original snapshot. Then I shut down that temporary instance and locked the file. Continuous replication would also have to send changes made after that point.”

A snapshot is like a photograph. The data in the picture stays the same when the original changes.

## What to show

On Server 3, the following checks read the verification marker and service state. They leave the image locked. The marker is written only after the database has passed its comparison, shut down and the image has been unmounted and closed.

```bash
stat -c '%a %U %y' /var/lib/applyweek-s3-seed/verified
systemctl is-active rabbitmq-server
ss -H -ltn '( sport = :3306 or sport = :33060 )' | wc -l
```

The expected results are a root-owned marker with mode 600, an active broker and zero MySQL TCP listeners. For an administrator, this additional check reads the LUKS header and confirms the corresponding device is closed. It does not ask for the vault passphrase.

```bash
base=/var/lib/applyweek-s3-seed
image=$(sudo cat "$base/verified") &&
sudo cryptsetup isLuks --type luks2 "$base/$image" &&
test ! -e "/dev/mapper/${image%.luks}" &&
echo 'PASS closed LUKS2 image'
```

On Server 2, use `python3 -IB ~/git/applyweek-integration/deploy/hosts/role_check.py`. Its replication result describes the **local** MySQL receiver. Keep that result separate from the Server 3 snapshot.

## Code walkthrough

1. [Verify MySQL packages](../deploy/replica/fetch-mysql.sh). The [package verifier](../deploy/replica/mysql-packages.py) checks the signed Oracle repository and each package. Server 3 uses a private MySQL 8.4 runtime. Its system package list and existing services stay in place.
2. [Read the source](../deploy/replica/export.php). The exporter uses the existing Production application account on Server 2. It checks the schema name, table list, engine, columns and primary keys. A read-only InnoDB transaction provides one view of all tables. Every row is serialized in primary-key order, with timestamps in UTC and IDs kept as strings.
3. [Transfer](../deploy/replica/transfer.py). The receiver makes a temporary key pair. The Mac passes the public key to Server 2 over host-checked SSH. Server 2 seals the data before sending it. The Mac relays only ciphertext and compares its SHA-256 to the receiver's result. The temporary key stays on Server 3. The one-use launcher references a specific transfer and must never be reused for another snapshot.
4. [Protect the disk copy](../deploy/replica/vault.py). The operator enters a separate passphrase in Terminal. A new 1 GiB LUKS2 file is created under `/var/lib/applyweek-s3-seed/`. The helper refuses an existing verified seed. The temporary systemd unit runs as the ordinary operator with a private network and swap disabled for that unit.
5. [Load](../deploy/replica/load-private.sh) and [compare](../deploy/replica/receive.php). The new MySQL instance uses a private socket. The receiver only accepts known table names and a reviewed [schema](../deploy/replica/schema.sql). It imports values in a transaction, enables read-only mode and compares every field with the decrypted source snapshot. The only data printed are counts. Once MySQL exits cleanly, the helper unmounts and locks the image. The launcher removes the temporary packet and key on success.

The vault passphrase is required for recovery. Store it separately in a password manager. Preserve the entire encrypted image, including its private database configuration. Never attach the image, real database files, credentials or temporary launcher to a code review. A failed run may leave a partial file without a marker. Investigate the last completed step before another attempt.

## Why this does not finish the replication requirement

The current Server 2 change log is shared by Production, Dev and QA. The installed receiver selects the Production schema when applying changes. Copying the unfiltered stream off Server 2 could transfer data from other environments. The snapshot avoids that by selecting only Production data at the source.

This copy has no associated binary log position. Do not start replication at a guessed log position or point the live application at the snapshot. A future continuous setup needs a Production-only change stream, a matching starting snapshot and checkpoint, and verification that later Production changes arrive while other environments stay excluded. Any change to the existing source or receiver requires a separate maintenance decision. No takeover was attempted.

## Reproduce the offline checks

From the repository root, run these without any database login.

```bash
php tests/replica_export_test.php
python3 -IB tests/seed_vault_test.py
bash tests/check.sh
```

These tests use invented data. They check the transfer format, wrong keys, tampering, wrong database names, size limits, refusal to overwrite an existing image and a failed handoff. The [synthetic import fixture](../deploy/replica/fixture.php) also exercises Unicode, a large session ID, quotes, empty strings and nulls in the private MySQL importer.
