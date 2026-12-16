# Check a running release

Run these commands from the project root as the normal web service user on Server 1. Replace the example version with the number on the package you are testing.

## Read-only checks

The script opens the login and registration forms, checks the version on packaged sites and confirms that private pages redirect a signed-out visitor to login. Versions through 1.0.11 predate My plan. For HTTPS use the public certificate that was verified during installation. Keep the private key on the server.

```bash
python3 -B tests/live_smoke.py dev
python3 -B tests/live_smoke.py qa --version 1.0.12
python3 -B tests/live_smoke.py prod --url https://192.168.64.7 --ca /etc/applyweek/site.crt --version 1.0.12
```

Production always uses GET requests. This proves the public website is serving the selected release. A signed-in Production session needs a separate manual check with an approved test account.

## Check the full workflow in Dev or QA

First confirm the matching backend and collector are running and that at least one recent job was first collected this week. Use the full test only when you want two new test accounts in the selected database.

```bash
python3 -B tests/live_smoke.py dev --run
python3 -B tests/live_smoke.py qa --version 1.0.12 --run
```

The script checks the local PHP service directory, port and RabbitMQ virtual host before registering users. Dev uses port 8085 and QA uses 8083. Each account has a separate cookie jar and a random password held only in memory.

1. Register two students with different career levels. Repeat the first registration once to generate a duplicate event. Confirm a wrong password fails and both correct logins succeed.
2. Check for distinct job IDs and select a real weekly match. Give both accounts the same career preference and compare their recommendations.
3. Save a listing for the first student, mark it applied and check history. Verify the second student still sees the opportunity and has an empty plan and history. This records a decision in ApplyWeek without applying to a city job.
4. Log both accounts out and check all private redirects again.

A pass returns exit code 0. Check the private summary in `~/applyweek-deploy/checks/` before approving a release. Each run leaves the two labeled test accounts in the selected database. Their names appear only in the private summary so an administrator can review them later. A failure can leave a partial signup. Check the report and web service before repeating a run.

Check the matching duplicate event on the log mirrors separately. Also use the browser to test interactive search and mobile layout. The script does not execute JavaScript.

To test the checker without any live services, run `python3 -B tests/live_smoke_test.py`.

## Browser test with a disposable database

From the Mac checkout, run `bash deploy/demo.sh` and leave that window open. After READY appears, run `node tests/jobs_browser.js` from the same checkout in a second window with Chrome installed and the Playwright package available to Node.

The browser checks a marker unique to the temporary stack on port 8091 before submitting forms. It registers a temporary student, signs in and checks current jobs at 320, 390, 768 and 1366 pixels. It tests a job ID, agency, career level, combined search, no results, clearing filters and a saved filter after a job action. It marks a job applied, finds it in History, signs out and checks the redirect. Stop the preview with Control-C to discard the temporary accounts.
