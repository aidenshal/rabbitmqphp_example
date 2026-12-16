"""Check one ApplyWeek website. Only local Dev and QA allow test signups."""
import argparse
from datetime import datetime, timezone
from http.client import HTTPException
from http.cookiejar import CookieJar
from pathlib import Path
import os
import re
import secrets
import ssl
import subprocess
import sys
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import (build_opener, HTTPCookieProcessor, HTTPRedirectHandler,
                            HTTPSHandler, ProxyHandler)


LOCAL = {"dev": "http://127.0.0.1:8085", "qa": "http://127.0.0.1:8083"}
PRIVATE = ("dashboard.php", "jobs.php", "plan.php")


class Failed(Exception):
    """Only fixed messages and public facts may appear in the report."""


def check(ok, message):
    if not ok:
        raise Failed(message)


def target(env, url, run, ca):
    if env == "prod":
        check(not run, "Production only supports read-only checks")
        url = (url or "https://192.168.64.7").rstrip("/")
        parts = urlsplit(url)
        check(parts.scheme == "https" and parts.hostname and not parts.username
              and not parts.password and not parts.path and not parts.query
              and not parts.fragment, "Use the HTTPS site origin only")
        return url
    check(not ca and url in (None, LOCAL[env]), "Use the designated loopback URL")
    return LOCAL[env]


def verify_worker_target(env):
    # Check the working directory of the actual PHP service, including a release link.
    unit = f"applyweek-{env}-web.service"
    pid = subprocess.check_output(["systemctl", "show", unit, "-p", "MainPID", "--value"],
                                  text=True, timeout=8).strip()
    check(pid.isdigit() and int(pid) > 0, "Start the matching web service first")
    proc = Path("/proc") / pid
    cwd = (proc / "cwd").resolve(strict=True)
    roots = [(Path.home() / "applyweek-deploy" / env / "current").resolve()]
    if env == "dev":
        roots.append((Path.home() / "applyweek-dev-frontend").resolve())
    args = (proc / "cmdline").read_bytes().split(b"\0")
    check(cwd in roots and urlsplit(LOCAL[env]).netloc.encode() in args,
          "Unexpected PHP service or port")
    # Let PHP parse its own file. Only a yes/no result leaves this process.
    code = """$cfg = @parse_ini_file('testRabbitMQ.ini', true);
              exit(($cfg['testServer']['VHOST'] ?? '') === $argv[1] ? 0 : 1);"""
    result = subprocess.run(["php", "-r", code, "applyweek_" + env], cwd=cwd,
                            capture_output=True, timeout=8)
    check(result.returncode == 0, "Wrong or unreadable RabbitMQ environment")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


class Browser:
    def __init__(self, url, ca=None):
        self.url = url
        self.client = build_opener(ProxyHandler({}), NoRedirect(), HTTPCookieProcessor(CookieJar()),
                                   HTTPSHandler(context=ssl.create_default_context(cafile=ca)))

    def can_submit(self):
        return self.url in LOCAL.values()

    def page(self, path, form=None, redirect=None):
        # Check redirects directly so form data and cookies never follow a Location.
        check(form is None or self.can_submit(), "Writes require a test site")
        body = urlencode(form).encode() if form is not None else None
        try:
            response = self.client.open(self.url + "/" + path, body, timeout=40)
        except HTTPError as error:
            response = error
        with response:
            if redirect:
                location = response.headers.get("Location", "")
                check(response.status in (302, 303) and location == redirect,
                      f"{path} expected redirect to {redirect}, got HTTP {response.status}")
                return
            check(response.status == 200, f"{path} returned HTTP {response.status}")
            return response.read().decode("utf-8")


def check_pages(browser, env, expected, run, report):
    planner = True
    if env != "dev" or expected:
        version = browser.page("version.txt").strip()
        check(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version), "Invalid release number")
        check(not expected or version == expected, "Wrong live version")
        report("PASS live version " + version)
        planner = tuple(map(int, version.split("."))) >= (1, 0, 12)
        check(planner or not run, "The planner needs version 1.0.12 or later")
    pages = PRIVATE if planner else PRIVATE[:2]
    for path in ("login.php", "register.php"):
        html = browser.page(path)
        check("<?php" not in html and "<?=" not in html, f"Unrendered PHP on {path}")
        marker = f'<form action="{path}"'
        check(marker in html, f"Missing form on {path}")
        if path == "register.php":
            # version.txt can change while an Apache process still serves old PHP.
            form, end, _ = html.partition(marker)[2].partition("</form>")
            check(end, "Incomplete registration form")
            for field in ("career_level", "keywords"):
                check((f'name="{field}"' in form) == planner,
                      "Registration preferences disagree with the live release")
            report("PASS registration form matches the release")
    for path in pages:
        browser.page(path, redirect="login.php")
    report(f"PASS signup and login forms, {len(pages)} protected pages")


def token(html, action):
    marker = 'action="logout.php"' if action == "logout" else f'name="action" value="{action}"'
    form = html.partition(marker)[2].partition("</form>")[0]
    field = re.search('name="csrf" value="([a-f0-9]{64})"', form)
    check(field, "Missing form token for " + action)
    return field[1]


def ids(html):
    return re.findall('id="job-([0-9]{1,32})"', html)


def exercise(url, names, report):
    check_accounts([Browser(url), Browser(url)], names, report)


def check_accounts(users, names, report):
    dashboards = []
    levels = ["Entry-Level", "Student"]
    try:
        for i, user in enumerate(users):
            name = names[i]
            password = secrets.token_hex(20)
            fields = dict(type="register", name="ApplyWeek test", username=name,
                          email=name+"@example.invalid", password=password, career_level=levels[i])
            user.page("register.php", fields, "login.php")
            login = dict(type="login", username=name, password=password)
            if i == 0:
                check("already in use" in user.page("register.php", fields), "Duplicate check failed")
                wrong = dict(login, password=secrets.token_hex(20))
                check("Invalid username or password" in user.page("login.php", wrong), "Bad login check failed")
            user.page("login.php", login, "dashboard.php")
            dashboard = user.page("dashboard.php")
            dashboards.append(dashboard)
            check(name in dashboard and f'value="{levels[i]}" selected' in dashboard,
                  "Missing personalized dashboard or signup preference")
        report("PASS two signups, duplicate rejected, incorrect password rejected, two logins")

        a, b = users
        jobs = a.page("jobs.php")
        listings = ids(jobs)
        check(listings and len(listings) == len(set(listings)), "Missing or repeated job IDs")
        report(f"PASS {len(listings)} distinct job cards")
        # Choose a real match without assuming the city always has both career levels.
        check(not set(ids(dashboards[0])) & set(ids(dashboards[1])), "Career levels overlap")
        i = 0 if set(ids(dashboards[0])).intersection(listings) else 1
        matches = ids(dashboards[i])
        check(matches, "No matches this week. Check first collection dates and the API import")
        user = users[1-i]
        edit = dict(action="save_preferences", career_level=levels[i], keywords="",
                    csrf=token(dashboards[1-i], "save_preferences"))
        user.page("dashboard.php", edit, "dashboard.php?notice=preferences#results")
        check(ids(user.page("dashboard.php")) == matches, "Edited preferences did not match")
        report("PASS both accounts see the same weekly jobs after selecting the same level")

        job = next((job_id for job_id in matches if job_id in listings), None)
        check(job, "Weekly job unavailable in the recent listings")
        save = dict(action="set_job_status", job_id=job, status="saved",
                    csrf=token(jobs, "set_job_status"))
        a.page("jobs.php", save, "jobs.php?notice=saved#results")
        plan = a.page("plan.php")
        check(ids(plan) == [job] and not ids(b.page("plan.php")), "Plans not isolated")
        apply = dict(save, status="applied", csrf=token(plan, "set_job_status"))
        a.page("plan.php", apply, "plan.php?notice=applied#results")
        history = a.page("plan.php?view=history")
        check(ids(history) == [job] and 'class="decision applied"' in history
              and not ids(a.page("plan.php")) and not ids(b.page("plan.php?view=history")),
              "Wrong account history or saved list")
        check(job not in ids(a.page("dashboard.php")) and job in ids(b.page("dashboard.php")),
              "Applied job incorrectly suggested or hidden from second account")
        report("PASS save, mark applied, history and private recommendations")
    finally:
        for user, dashboard in zip(users, dashboards):
            user.page("logout.php", {"csrf": token(dashboard, "logout")}, "login.php")
            for path in PRIVATE:
                user.page(path, redirect="login.php")
    report("PASS both accounts logged out and all protected pages redirected")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("env", choices=["dev", "qa", "prod"])
    parser.add_argument("--version", help="Require this exact version.txt")
    parser.add_argument("--run", action="store_true", help="Create two labeled Dev or QA accounts")
    parser.add_argument("--url", help="Production HTTPS origin")
    parser.add_argument("--ca", help="Trusted public certificate for the Production site")
    args = parser.parse_args()
    os.umask(0o077)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    run_id = secrets.token_hex(6)
    folder = Path.home() / "applyweek-deploy/checks"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = folder / f"{args.env}-{stamp}-{run_id}.log"
    print("Report", path)
    with path.open("x") as log:
        def report(message):
            print(message)
            print(message, file=log, flush=True)
        try:
            url = target(args.env, args.url, args.run, args.ca)
            check_pages(Browser(url, args.ca), args.env, args.version, args.run, report)
            if args.run:
                verify_worker_target(args.env)
                names = [f"smoke_{args.env}_{run_id}_{suffix}" for suffix in ("a", "b")]
                print("Test names", *names, file=log, flush=True)
                exercise(url, names, report)
            report("PASS " + args.env + (" account workflow" if args.run else " read-only checks"))
        except Failed as error:
            report("FAIL " + str(error))
            return 1
        except (OSError, HTTPException, ValueError, subprocess.SubprocessError) as error:
            report("FAIL connection, certificate or local service check: " + type(error).__name__)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
