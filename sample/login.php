<?php

$responseMessage = "";
$isSuccess = false;

if ($_SERVER["REQUEST_METHOD"] === "POST") {
    $username = $_POST['username'] ?? '';
    $password = $_POST['password'] ?? '';
    $type = $_POST['type'] ?? '';

    if ($type === "login") {
        $projectRoot = dirname(__DIR__);
        chdir($projectRoot);

        require_once $projectRoot . '/path.inc';
        require_once $projectRoot . '/get_host_info.inc';
        require_once $projectRoot . '/rabbitMQLib.inc';

        try {
            $client = new rabbitMQClient(
                $projectRoot . '/testRabbitMQ.ini',
                'testServer'
            );

            $request = [
                'type' => 'login',
                'username' => $username,
                'password' => $password,
                'message' => 'Web form login attempt'
            ];

            $response = $client->send_request($request, throwOnError: true);
            if (!is_array($response) || !is_bool($response['ok'] ?? null)
                || ($response['error'] ?? '') === 'server_error') {
                throw new RuntimeException('Backend unavailable');
            }
        } catch (Throwable $error) {
            http_response_code(503);
            exit('This service is temporarily unavailable. Please try again later.');
        }

        if ($response['ok'] &&
            is_string($response['token'] ?? null)) {
            setcookie('IT490_SESSION', $response['token'], [
                'expires' => time() + 1800,
                'path' => '/',
                'httponly' => true,
                'samesite' => 'Lax',
                'secure' => !empty($_SERVER['HTTPS'])
                    && $_SERVER['HTTPS'] !== 'off'
            ]);

            header("Location: dashboard.php");
            exit;
        }

        $responseMessage = "Login failed. Invalid username or password.";
        $isSuccess = false;
    }
}
?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="stylesheet" href="assets/style.css">
    <title>Login | ApplyWeek</title>
</head>
<body>
    <?php require __DIR__ . '/auth-header.php'; ?>

    <main class="auth wrap">

    <div class="auth-art">
        <p>New York City</p>
        <h1>Work for the city you call home.</h1>
        <p>Find city jobs and track your applications in one place.</p>
    </div>

    <section class="auth-form">
        <h2>Welcome back</h2>
        <p>Log in to your ApplyWeek account.</p>

    <?php if ($responseMessage !== ''): ?>
        <p role="alert" style="color: #b00020;">
            <?= htmlspecialchars($responseMessage, ENT_QUOTES, 'UTF-8') ?>
        </p>
    <?php endif; ?>

    <form action="login.php" method="POST">
        <input type="hidden" name="type" value="login">

        <label for="username">Username:</label>
        <input
            type="text"
            id="username"
            name="username"
            autocomplete="username"
            required
        >

        <label for="password">Password:</label>
        <input
            type="password"
            id="password"
            name="password"
            autocomplete="current-password"
            required
        >

        <button type="submit" class="primary" >Log In</button>

        <p>
            Don't have an account?
            <a href="register.php">Register here</a>
        </p>
    </form>
    </section>
</main>
</body>
</html>
