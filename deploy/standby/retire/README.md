# Protect the temporary enrollment copies

Use [protect.py](protect.py) only on the original staging directories, after installing the matching credentials. The operator supplies the absolute staging directory without showing any secrets. Keep the working credentials and the enrollment copies outside Git, deployment packages, browser downloads and review bundles.

The program checks the host, operator, expected file list, local permissions and matching installed credentials. It compares the broker cookie on broker nodes and validates the salted password digests where both sides are available. It checks the installed worker credential on Server 2. It refuses to traverse symlinks and checks file identities across the ownership change.

Run the following locally with the path variable set to the actual enrollment directory. Server 2 uses its original private directory. Each broker uses its own keys directory.

```bash
sudo /usr/bin/python3 -IB deploy/standby/retire/protect.py "${ENROLLMENT_DIR:?}"
stat -c '%a %U %G' "${ENROLLMENT_DIR:?}"
```

The result should be `700 root root`. The files remain on the host with mode 0600. The operating services get their own credentials separately. Once protected, the original enrollment launcher cannot be used as an ordinary user to read these copies. This is access control, not deletion, key rotation or disk encryption. Keep the paths private for future operator review.

Run `python3 -IB deploy/standby/retire/test_protect.py` with invented credentials for an offline review.
