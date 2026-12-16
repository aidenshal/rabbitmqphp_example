#!/usr/bin/php
<?php

chdir(__DIR__);

require_once __DIR__ . '/path.inc';
require_once __DIR__ . '/get_host_info.inc';
require_once __DIR__ . '/rabbitMQLib.inc';
require_once __DIR__ . '/login.php.inc';

function doLogin($username, $password)
{
    $db = new loginDB();
    return $db->validateLogin($username, $password);
}

function doRegister($name, $username, $email, $password, $level, $keywords)
{
    $db = new loginDB();
    return $db->registerUser($name, $username, $email, $password, $level, $keywords);
}

function requestProcessor($request)
{
    try {
        return dispatchRequest($request);
    } catch (Throwable $error) {
        applyweekEvent('backend_unavailable', __DIR__ . '/testRabbitMQ.ini');
        return ['ok' => false, 'error' => 'server_error',
                'message' => 'The service is temporarily unavailable.'];
    }
}

function dispatchRequest($request)
{
    if (!is_array($request)
        || !is_string($request['type'] ?? null)) {
        return [
            'ok' => false,
            'error' => 'invalid_request'
        ];
    }


    switch ($request['type']) {
        case 'login':
            return doLogin(
                $request['username'] ?? '',
                $request['password'] ?? ''
            );

        case 'register':
            return doRegister(
                $request['name'] ?? '',
                $request['username'] ?? '',
                $request['email'] ?? '',
                $request['password'] ?? '',
                $request['career_level'] ?? '',
                $request['keywords'] ?? ''
            );

        case 'validate_session':
            $db = new loginDB();
            return $db->validateSession($request['token'] ?? '');

        case 'logout':
            $db = new loginDB();
            return $db->logoutSession($request['token'] ?? '');

        case 'import_jobs':
            $db = new loginDB();
            return $db->importJobs($request['jobs'] ?? []);

        case 'get_jobs':
            $db = new loginDB();
            return $db->getJobs($request['token'] ?? '');

        case 'save_preferences':
        case 'set_job_status':
            $db = new loginDB();
            return $db->updatePlanner($request);

        default:
            return [
                'ok' => false,
                'error' => 'unsupported_message_type'
            ];
    }
}

$server = new rabbitMQServer(
    __DIR__ . '/testRabbitMQ.ini',
    'testServer'
);

echo "testRabbitMQServer BEGIN".PHP_EOL;
$server->process_requests('requestProcessor');
