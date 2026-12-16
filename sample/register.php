<?php

ini_set('display_errors', '0');
ini_set('log_errors', '1');
error_reporting(E_ALL);

$responseMessage = '';

if (($_SERVER['REQUEST_METHOD'] ?? '') === 'POST') {
    $name = $_POST['name'] ?? '';
    $username = $_POST['username'] ?? '';
    $email = $_POST['email'] ?? '';
    $password = $_POST['password'] ?? '';
    $type = $_POST['type'] ?? '';

    if ($type === 'register') {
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

            $response = $client->send_request([
                'type' => 'register',
                'career_level' => $_POST['career_level'] ?? '',
                'keywords' => $_POST['keywords'] ?? '',
                'name' => $name,
                'username' => $username,
                'email' => $email,
                'password' => $password,
                'message' => 'Web form registration attempt'
            ], throwOnError: true);
            if (!is_array($response) || !is_bool($response['ok'] ?? null)
                || ($response['error'] ?? '') === 'server_error') {
                throw new RuntimeException('Backend unavailable');
            }
        } catch (Throwable $error) {
            http_response_code(503);
            exit('This service is temporarily unavailable. Please try again later.');
        }

        if (is_array($response)
            && ($response['ok'] ?? false) === true) {
            header('Location: login.php');
            exit;
        }

        $responseMessage =
            is_array($response)
            && is_string($response['message'] ?? null)
                ? $response['message']
                : 'Registration failed. Please try again.';
    }
}

?>
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <link rel="stylesheet" href="assets/style.css">
    <title>Register | ApplyWeek</title>
</head>
<body>
    <?php require __DIR__ . '/auth-header.php'; ?>

    <main class="auth wrap">
        <div class="auth-art">
            <p>New York City</p>
            <h1>Your next opportunity starts here.</h1>
            <p>Explore city jobs and find opportunities that fit your goals.</p>
        </div>

        <section class="auth-form">
            <h2>Create an account</h2>
            <p>Join ApplyWeek to start exploring city jobs.</p>

            <?php if ($responseMessage !== ''): ?>
                <p role="alert" style="color: #b00020;">
                    <?= htmlspecialchars($responseMessage, ENT_QUOTES, 'UTF-8') ?>
                </p>
            <?php endif; ?>

            <form action="register.php" method="POST">
                <input type="hidden" name="type" value="register">

                <label for="name">Name</label>
                <input
                    type="text"
                    id="name"
                    name="name"
                    maxlength="100"
                    required
                >

                <label for="username">Username</label>
                <input
                    type="text"
                    id="username"
                    name="username"
                    maxlength="32"
                    autocomplete="username"
                    required
                >

                <label for="email">Email</label>
                <input
                    type="text"
                    id="email"
                    name="email"
                    inputmode="email"
                    maxlength="254"
                    autocomplete="email"
                    required
                >

                <label for="password">
                    Password <small>(at least 5 characters)</small>
                </label>
                <input
                    type="password"
                    id="password"
                    name="password"
                    minlength="5"
                    maxlength="72"
                    autocomplete="new-password"
                    required
                >

                <details class="signup-preferences">
                    <summary>Set job preferences (optional)</summary>
                    <label for="career_level">Career level</label>
                    <select name="career_level" id="career_level">
                        <option value="">Any level</option>
                        <option>Student</option>
                        <option>Entry-Level</option>
                    </select>
                    <label for="keywords">Keywords</label>
                    <input id="keywords" name="keywords" maxlength="120"
                           placeholder="network, data, parks" aria-describedby="keyword-help">
                    <small id="keyword-help">Separate phrases with commas. You can edit these on your dashboard.</small>
                </details>

                <button type="submit" class="primary">Create Account</button>

                <p>
                    Already have an account?
                    <a href="login.php">Log in</a>
                </p>
            </form>
        </section>
    </main>
</body>
</html>
