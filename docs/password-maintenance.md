# Checking older ApplyWeek credentials

Registration calls PHP's `password_hash`. Login checks the submitted password with `password_verify`. The stored string includes the algorithm parameters and a random salt. Two people who pick the same password normally have different stored strings. The audit can count formats without learning or displaying anyone’s password.

## Count first

From the reviewed checkout on Server 2, run the following as the backend user. The service’s private INI file stays on that machine.

```sh
php tools/password_audit.php ~/git/applyweek-integration/config/private/database.ini
```

The audit opens a read-only transaction. It returns counts in JSON. A nonzero exit means the check failed. Before the Production migration, the audit can use the original loopback connection. After cutover, the Production INI must select `socket=/run/applyweek-hsb/mysql.sock`. The audit checks server ID 49002 so it cannot silently count users from the old copy.

| Counter | Meaning |
| --- | --- |
| `total` | All users in the selected schema. |
| `recognized` | PHP identifies the hash format. This says nothing about whether the owner remembers their password. |
| `rehash_on_login` | A subset of recognized hashes differs from today’s PHP default settings. The audit never upgrades these. |
| `missing` | Empty or null credential. |
| `review` | Unknown nonempty values, including the protected group. Unknown format alone cannot establish plaintext storage. |
| `hex_32` through `hex_128` | Hexadecimal strings grouped by length. The characters alone cannot establish the algorithm. |
| `unrecognized` | Remaining unclassified strings. |
| `protected_crypt` | Some older formats can still work through PHP’s compatibility checks. The ordinary lock operation skips all of them. `bcrypt_variant`, `modular`, `des_syntax` and `other_protected` break down that count. |
| `eligible` | The maximum number the ordinary lock operation would disable. This equals missing plus review minus protected. |
| `locked` | Accounts previously disabled by this tool. They retain their account IDs, saved jobs and history. |

Check that `recognized + missing + review + locked = total`. Count a protected entry only once. Its syntax can justify further review but cannot prove a working login.

## Preview an authorized maintenance window

Maintenance uses Server 2’s local MySQL administrator socket. The allowed targets are `dev` for `applyweek_dev`, `qa` for `applyweek_qa` and `prod` for `login`. The website, deployment and audit scripts never invoke a change. Run only reviewed code with sudo.

Production maintenance requires the root-owned cutover marker `/var/lib/applyweek-primary-ready`, the private administrator file `/etc/applyweek-hsb/client.cnf` and the dedicated socket above. If a check fails, stop and confirm which instance serves Production. Keep the contents of the administrator file private.

The following example assumes a fresh audit found 16 total, six eligible and one protected. Replace all three numbers with current counts. Both previews are read-only. Each reports its own `would_change` count.

```sh
sudo php tools/password_maintenance.php prod
sudo php tools/password_maintenance.php prod lock 16 6 1
sudo php tools/password_maintenance.php prod lock-protected 16 6 1
```

Before an actual change, obtain explicit account maintenance approval, check a private backup and recovery plan, and pause logins during the operation. This last step keeps any requests that already read an old credential from issuing a fresh session during a lock. Keep the backup and any database logs private. Password replacement cannot be undone by switching the frontend release.

1. For an approved ordinary lock only, append `--apply` to the reviewed `lock` preview. Type the requested confirmation into the terminal. With the example above, the tool expects `LOCK prod 6`. All recognized, protected and previously locked accounts stay unchanged.
2. Rerun the read-only audit. In this example the new counts would be 16 total, zero eligible and one protected. A stale preview will now fail.
3. Leave a potentially working credential alone unless the responsible owner separately approves disabling that specific account. The independent `lock-protected` operation requires exactly one protected record. Review its fresh preview first. In this example it would be `sudo php tools/password_maintenance.php prod lock-protected 16 0 1`. Only after that separate approval append `--apply` and confirm `LOCK PROTECTED prod 1`. This can disable a working login.
4. Rerun the audit, review `changed` and `sessions_revoked`, and verify a known unaffected test account still works after resuming logins. Keep only aggregate evidence.

Each lock replaces the old value with a marked, salted hash of an independent 256-bit random secret. The tool discards the secret. A locked account needs recovery. The tool checks the counts again while holding database row locks, revokes all unrevoked sessions for the selected users and compares every credential with its expected value before committing. An error during changes rolls back the transaction. If a connection drops, audit again before taking further action.

## Recover one verified owner

Privately establish ownership using the institution's approved identity process. The software checks that the supplied ID and exact username belong to the same account. The operator remains responsible for proof of identity. Keep the screen and terminal private and prevent input recording.

```sh
sudo php tools/password_maintenance.php prod recover 16
```

Use the current total. The dry run asks for the account number and username without echoing either. It must return `would_change` equal to 1. Only a locked or eligible account can be recovered. A recognized or protected account fails this check.

If authorized, repeat with `--apply`, confirm `OWNER VERIFIED prod 1`, and have the owner enter their new password twice. Passwords never go in command arguments, files, chat or environment variables. The current site requires at least five characters and at most 72 bytes. Choose a long unique password. Recovery revokes outstanding sessions. The owner should sign in again and verify their saved data.

## Test without real users

```sh
php tests/password_maintenance.php
python3 -IB tests/password_lab.py
```

The first test needs PHP PDO SQLite and runs in memory. The second uses the existing Linux MySQL scratch helper and PHP PDO MySQL as an ordinary account. It creates a temporary private database with networking off. Both tests use made-up accounts and check previews, count mismatches, recognized hashes, alternate formats, independent lock values, an injected mid-change failure, session revocation and one verified-account recovery.
