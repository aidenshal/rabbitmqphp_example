#!/usr/bin/php
<?php

chdir(__DIR__);

require_once __DIR__ . '/path.inc';
require_once __DIR__ . '/get_host_info.inc';
require_once __DIR__ . '/rabbitMQLib.inc';
require_once __DIR__ . '/login.php.inc';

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

function dispatchRequest($request, ?loginDB $db = null)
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
            $db ??= new loginDB();
            return $db->validateLogin(
                $request['username'] ?? '',
                $request['password'] ?? ''
            );

        case 'register':
            $db ??= new loginDB();
            return $db->registerUser(
                $request['name'] ?? '',
                $request['username'] ?? '',
                $request['email'] ?? '',
                $request['password'] ?? '',
                $request['career_level'] ?? '',
                $request['keywords'] ?? ''
            );

        case 'validate_session':
            $db ??= new loginDB();
            return $db->validateSession($request['token'] ?? '');

        case 'logout':
            $db ??= new loginDB();
            return $db->logoutSession($request['token'] ?? '');

        case 'import_jobs':
            $db ??= new loginDB();
            return $db->importJobs($request['jobs'] ?? []);

        case 'planner_ready':
            $db ??= new loginDB();
            return $db->plannerReady();

        case 'get_jobs':
            $db ??= new loginDB();
            return $db->getJobs($request['token'] ?? '');

        case 'save_preferences':
        case 'set_job_status':
            $db ??= new loginDB();
            return $db->updatePlanner($request);

        default:
            return [
                'ok' => false,
                'error' => 'unsupported_message_type'
            ];
    }
}

// The integration test loads the same dispatcher without starting a live consumer.
if (realpath($_SERVER['SCRIPT_FILENAME'] ?? '') === __FILE__) {
    $server = new rabbitMQServer(
        __DIR__ . '/testRabbitMQ.ini',
        'testServer'
    );

    echo "testRabbitMQServer BEGIN".PHP_EOL;
    $server->process_requests('requestProcessor');
}
