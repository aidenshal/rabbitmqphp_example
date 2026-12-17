<?php
// Read-only. Only totals leave this process, even on a database error.
if (PHP_SAPI !== 'cli') {
    exit(2);
}

const LOCKED_PASSWORD_PREFIX = '!applyweek-locked-v1!';

function passwordCategory(?string $stored): string
{
    if ($stored === null || $stored === '') {
        return 'missing';
    }
    if (str_starts_with($stored, LOCKED_PASSWORD_PREFIX)) {
        $hash = substr($stored, strlen(LOCKED_PASSWORD_PREFIX));
        return password_get_info($hash)['algoName'] !== 'unknown' ? 'locked' : 'protected_crypt';
    }
    if (password_get_info($stored)['algoName'] !== 'unknown') {
        return 'recognized';
    }
    // password_verify can also accept crypt formats outside password_get_info.
    // Leave modular hashes, DES lengths and tagged credentials for manual review.
    $size = strlen($stored);
    if (in_array($stored[0], ['$', '{', '_', '!', '*'], true)
        || in_array($size, [13, 20], true) || str_contains($stored, "\0")) {
        return 'protected_crypt';
    }
    // Length and alphabet alone do not identify the algorithm or prove plaintext.
    if (in_array($size, [32, 40, 64, 96, 128], true)
        && preg_match('/\A[0-9a-f]+\z/i', $stored)) {
        return 'hex_' . $size;
    }
    return 'unrecognized';
}

function protectedSyntax(string $stored): string
{
    if (preg_match('/\A\$2[abxy]\$[0-9]{2}\$[.\/a-zA-Z0-9]{53}\z/', $stored)) {
        return 'bcrypt_variant';
    }
    if ($stored[0] === '$') {
        return 'modular';
    }
    if (preg_match('/\A_?[.\/a-zA-Z0-9]{13,19}\z/', $stored)
        && (strlen($stored) === 13 || (strlen($stored) === 20 && $stored[0] === '_'))) {
        return 'des_syntax';
    }
    return 'other_protected';
}

function eligiblePassword(string $category): bool
{
    return in_array($category, ['missing', 'unrecognized', 'hex_32', 'hex_40',
        'hex_64', 'hex_96', 'hex_128'], true);
}

function passwordCounts(iterable $rows): array
{
    $counts = array_fill_keys(['total', 'recognized', 'review', 'missing',
        'rehash_on_login', 'locked', 'protected_crypt', 'hex_32', 'hex_40',
        'hex_64', 'hex_96', 'hex_128', 'unrecognized', 'eligible',
        'bcrypt_variant', 'modular', 'des_syntax', 'other_protected'], 0);
    foreach ($rows as $row) {
        $category = passwordCategory($row['password']);
        $counts['total']++;
        $counts[$category]++;
        if ($category === 'recognized') {
            if (password_needs_rehash($row['password'], PASSWORD_DEFAULT)) {
                $counts['rehash_on_login']++;
            }
        } elseif ($category !== 'missing' && $category !== 'locked') {
            $counts['review']++;
        }
        if ($category === 'protected_crypt') {
            $counts[protectedSyntax($row['password'])]++;
        }
        if (eligiblePassword($category)) {
            $counts['eligible']++;
        }
    }
    return $counts;
}

// Share exactly the same classification rules with the maintenance tool.
if (defined('APPLYWEEK_AUDIT_LIBRARY')) {
    return;
}
if ($argc !== 2) {
    fwrite(STDERR, "Usage: php tools/password_audit.php /path/to/private/database.ini\n");
    exit(2);
}
ini_set('display_errors', '0');
ini_set('log_errors', '0');
try {
    $config = @parse_ini_file($argv[1], false, INI_SCANNER_RAW);
    if (!is_array($config) || !isset($config['user'], $config['password'], $config['database'])) {
        throw new RuntimeException('Missing settings');
    }
    mysqli_report(MYSQLI_REPORT_STRICT | MYSQLI_REPORT_ERROR);
    // A missing Production socket after migration must never select the old users table.
    $socket = $config['socket'] ?? null;
    if ($socket === null) {
        if ($config['database'] === 'login' && file_exists('/var/lib/applyweek-primary-ready')) {
            throw new RuntimeException('Production configuration is stale');
        }
        $db = new mysqli('127.0.0.1', $config['user'], $config['password'], $config['database']);
    } else {
        if ($config['database'] !== 'login' || $socket !== '/run/applyweek-hsb/mysql.sock') {
            throw new RuntimeException('Wrong socket');
        }
        $db = new mysqli('localhost', $config['user'], $config['password'], 'login', 0, $socket);
    }
    $server = $db->query('SELECT @@server_id, @@read_only, @@super_read_only')->fetch_row();
    if ((int) $server[0] !== ($socket === null ? 1 : 49002) || $server[1] || $server[2]) {
        throw new RuntimeException('Unexpected worker database');
    }
    $db->begin_transaction(MYSQLI_TRANS_START_READ_ONLY);
    $counts = passwordCounts($db->query('SELECT password FROM users', MYSQLI_USE_RESULT));
    $db->commit();
    echo json_encode($counts, JSON_THROW_ON_ERROR), PHP_EOL;
} catch (Throwable $error) {
    fwrite(STDERR, "Could not complete the password format count. Check backend settings.\n");
    exit(1);
}
