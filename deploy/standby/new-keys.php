<?php
// Run only in a new private directory on the Production backend.
declare(strict_types=1);
if (PHP_SAPI !== 'cli' || gethostname() !== 'it490server2'
    || (fileperms('.') & 077) !== 0 || file_exists('private')) {
    exit(2);
}
umask(0077);
mkdir('private', 0700);
chdir('private');
function savePrivate(string $file, $data): void {
    $bytes = is_string($data) ? $data : json_encode($data, JSON_THROW_ON_ERROR);
    $out = fopen($file, 'xb');
    if (!$out || fwrite($out, $bytes) !== strlen($bytes)) {
        throw new RuntimeException('Private staging failed');
    }
    fclose($out);
}
$pair = sodium_crypto_box_keypair();
$public = bin2hex(sodium_crypto_box_publickey($pair));
$hashes = [];
foreach (['aw_web','aw_worker','aw_collector','aw_logs'] as $user) {
    $password = bin2hex(random_bytes(32));
    $salt = random_bytes(4);
    $hashes[$user] = base64_encode($salt . hash('sha256', $salt . $password, true));
    $record = compact('user','password');
    if ($user === 'aw_worker') {
        $record['worker_key'] = bin2hex($pair);
    } elseif ($user !== 'aw_logs') {
        $record['worker_public'] = $public;
    }
    savePrivate($user.'.json', $record);
}
savePrivate('hashes.json', $hashes);
savePrivate('cookie', bin2hex(random_bytes(28)));
echo "PASS generated independent service identities. No secret output.\n";
