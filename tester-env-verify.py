#!/usr/bin/env python3
"""Deterministic verification script for Countly Community Edition."""

from __future__ import annotations

import argparse
import base64
import http.cookiejar
import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any


WEB_APP_NAME = "Northstar Web"
WEB_APP_KEY = "northstarweb0000000000000000000000000001"
MOBILE_APP_NAME = "Northstar Mobile"
MOBILE_APP_KEY = "northstarmobile0000000000000000000000002"
ANALYST_EMAIL = "analyst@northstar.example"
DASHBOARD_NAME = "Northstar Executive Overview"


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def get_json(base_url: str, path: str, params: dict[str, Any]) -> Any:
    query = urllib.parse.urlencode(params)
    url = f"{base_url}{path}?{query}"
    with urllib.request.urlopen(url, timeout=30) as resp:
        assert_true(resp.status == 200, f"GET {url} returned HTTP {resp.status}")
        return json.loads(resp.read().decode("utf-8"))


def get_api_key(base_url: str, email: str, password: str) -> str:
    token = base64.b64encode(f"{email}:{password}".encode("utf-8")).decode("ascii")
    req = urllib.request.Request(
        f"{base_url}/api-key", headers={"Authorization": f"Basic {token}"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        assert_true(resp.status == 200, f"GET /api-key returned HTTP {resp.status}")
        key = resp.read().decode("utf-8").strip()
        assert_true(bool(key) and key != "-1", f"Invalid api_key response: {key!r}")
        return key


def verify_web_login(base_url: str, email: str, password: str) -> None:
    for path in ("/o/ping", "/ping", "/login"):
        with urllib.request.urlopen(f"{base_url}{path}", timeout=20) as resp:
            assert_true(resp.status == 200, f"GET {path} returned HTTP {resp.status}")

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    login_html = opener.open(f"{base_url}/login", timeout=20).read().decode("utf-8")
    m = re.search(
        r'name="_csrf"[^>]*value="([^"]+)"|value="([^"]+)"[^>]*name="_csrf"',
        login_html,
    )
    csrf = (m.group(1) or m.group(2)) if m else ""
    assert_true(bool(csrf), "Could not extract _csrf token from /login")

    body = urllib.parse.urlencode(
        {"username": email, "password": password, "_csrf": csrf}
    ).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/login",
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with opener.open(req, timeout=20) as resp:
        final_url = resp.geturl()
        html = resp.read().decode("utf-8", errors="replace")
        assert_true(resp.status == 200, f"Authenticated dashboard returned HTTP {resp.status}")
        assert_true("/dashboard" in final_url, f"Expected redirect to /dashboard, got {final_url}")
        assert_true("/initial-setup" not in final_url, f"Unexpected /initial-setup redirect: {final_url}")
        assert_true("/initial-consent" not in final_url, f"Unexpected /initial-consent redirect: {final_url}")
        assert_true("Countly" in html, "Dashboard HTML did not contain Countly")


def verify_seeded_state(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    verify_web_login(base_url, args.admin_email, args.admin_password)
    api_key = get_api_key(base_url, args.admin_email, args.admin_password)

    # 1. Applications
    apps_resp = get_json(base_url, "/o/apps/all", {"api_key": api_key})
    admin_apps = apps_resp.get("admin_of", {})
    by_name = {app["name"]: app for app in admin_apps.values()}
    assert_true("Smoke App" not in by_name, "Smoke App should not remain after seed")
    assert_true(WEB_APP_NAME in by_name, f"Missing {WEB_APP_NAME}")
    assert_true(MOBILE_APP_NAME in by_name, f"Missing {MOBILE_APP_NAME}")

    web_app = by_name[WEB_APP_NAME]
    mob_app = by_name[MOBILE_APP_NAME]
    assert_true(web_app.get("key") == WEB_APP_KEY, f"Unexpected web app key: {web_app.get('key')}")
    assert_true(mob_app.get("key") == MOBILE_APP_KEY, f"Unexpected mobile app key: {mob_app.get('key')}")
    web_id = str(web_app["_id"])
    mob_id = str(mob_app["_id"])

    web_details = get_json(base_url, "/o/apps/details", {"api_key": api_key, "app_id": web_id})
    mob_details = get_json(base_url, "/o/apps/details", {"api_key": api_key, "app_id": mob_id})
    assert_true(
        web_details.get("app", {}).get("owner") == "Tester Admin",
        f"Unexpected web app owner: {web_details}",
    )
    assert_true(
        any(u.get("username") == ANALYST_EMAIL for u in web_details.get("user", [])),
        f"Analyst not listed as user of {WEB_APP_NAME}: {web_details.get('user')}",
    )
    assert_true(
        any(u.get("username") == ANALYST_EMAIL for u in mob_details.get("admin", [])),
        f"Analyst not listed as admin of {MOBILE_APP_NAME}: {mob_details.get('admin')}",
    )

    # 2. Members & onboarding flags
    users_resp = get_json(base_url, "/o/users/all", {"api_key": api_key})
    users_by_email = {u.get("email"): u for u in users_resp.values()}
    assert_true(args.admin_email in users_by_email, f"Missing admin user {args.admin_email}")
    assert_true(ANALYST_EMAIL in users_by_email, f"Missing analyst user {ANALYST_EMAIL}")
    assert_true(
        users_by_email[args.admin_email].get("subscribe_newsletter") is False,
        "Admin subscribe_newsletter must be false",
    )
    analyst = users_by_email[ANALYST_EMAIL]
    assert_true(analyst.get("full_name") == "Maya Lin", f"Unexpected analyst name: {analyst.get('full_name')}")
    assert_true(analyst.get("global_admin") is False, "Analyst must not be global_admin")
    assert_true(analyst.get("subscribe_newsletter") is False, "Analyst subscribe_newsletter must be false")

    # 3. Dashboard metrics (Northstar Web & Northstar Mobile)
    web_dash = get_json(base_url, "/o/analytics/dashboard", {"api_key": api_key, "app_id": web_id})
    expected_web = {
        "30days": (17, 12, 12),
        "7days": (13, 11, 8),
        "today": (4, 4, 2),
    }
    for period, (sess, tot_u, new_u) in expected_web.items():
        d = web_dash.get(period, {}).get("dashboard", {})
        assert_true(d.get("total_sessions", {}).get("total") == sess, f"Web {period} sessions={d.get('total_sessions')}")
        assert_true(d.get("total_users", {}).get("total") == tot_u, f"Web {period} total_users={d.get('total_users')}")
        assert_true(d.get("new_users", {}).get("total") == new_u, f"Web {period} new_users={d.get('new_users')}")

    mob_dash = get_json(base_url, "/o/analytics/dashboard", {"api_key": api_key, "app_id": mob_id})
    expected_mob = {
        "30days": (8, 6, 6),
        "7days": (6, 6, 4),
        "today": (2, 2, 1),
    }
    for period, (sess, tot_u, new_u) in expected_mob.items():
        d = mob_dash.get(period, {}).get("dashboard", {})
        assert_true(d.get("total_sessions", {}).get("total") == sess, f"Mob {period} sessions={d.get('total_sessions')}")
        assert_true(d.get("total_users", {}).get("total") == tot_u, f"Mob {period} total_users={d.get('total_users')}")
        assert_true(d.get("new_users", {}).get("total") == new_u, f"Mob {period} new_users={d.get('new_users')}")

    # 4. Countries
    countries = get_json(base_url, "/o/analytics/countries", {"api_key": api_key, "app_id": web_id})
    codes_30d = {c.get("code") for c in countries.get("30days", [])}
    assert_true(codes_30d == {"us", "gb", "de", "ca"}, f"Unexpected web 30d countries: {codes_30d}")

    # 5. Events & Views & Sources & Browsers
    web_events = get_json(base_url, "/o", {"api_key": api_key, "app_id": web_id, "method": "get_events"})
    assert_true(
        {"page_cta_click", "signup_completed", "checkout_completed", "report_exported"}.issubset(
            set(web_events.get("list", []))
        ),
        f"Unexpected web events list: {web_events.get('list')}",
    )
    mob_events = get_json(base_url, "/o", {"api_key": api_key, "app_id": mob_id, "method": "get_events"})
    assert_true(
        {"onboarding_step", "item_bookmarked"}.issubset(set(mob_events.get("list", []))),
        f"Unexpected mobile events list: {mob_events.get('list')}",
    )

    web_views = get_json(
        base_url, "/o", {"api_key": api_key, "app_id": web_id, "method": "views", "action": "getTable", "period": "30days"}
    )
    view_names = {row.get("view") for row in web_views.get("aaData", [])}
    assert_true(
        view_names == {"/home", "/pricing", "/checkout", "/docs/getting-started"},
        f"Unexpected web views: {view_names}",
    )
    mob_views = get_json(
        base_url, "/o", {"api_key": api_key, "app_id": mob_id, "method": "views", "action": "getTable", "period": "30days"}
    )
    mob_view_names = {row.get("view") for row in mob_views.get("aaData", [])}
    assert_true(
        mob_view_names == {"HomeScreen", "FeedScreen", "SettingsScreen"},
        f"Unexpected mobile views: {mob_view_names}",
    )

    sources = get_json(base_url, "/o", {"api_key": api_key, "app_id": web_id, "method": "sources"})
    assert_true(bool(sources), "Web sources response is empty")
    browsers = get_json(base_url, "/o", {"api_key": api_key, "app_id": web_id, "method": "browser"})
    assert_true(bool(browsers), "Web browser response is empty")

    # 6. Dashboards, Alerts, Remote Config
    dashboards = get_json(base_url, "/o/dashboards/all", {"api_key": api_key})
    dash = next((d for d in dashboards if d.get("name") == DASHBOARD_NAME), None)
    assert_true(dash is not None, f"Missing dashboard {DASHBOARD_NAME}")
    assert_true(len(dash.get("widgets", [])) == 3, f"Expected 3 widgets on dashboard, got {len(dash.get('widgets', []))}")

    alerts_resp = get_json(base_url, "/o/alert/list", {"api_key": api_key})
    alerts = {a.get("alertName"): a for a in alerts_resp.get("alertsList", [])}
    assert_true("Northstar Web Traffic Drop" in alerts, "Missing alert Northstar Web Traffic Drop")
    assert_true("Checkout Volume Spike" in alerts, "Missing alert Checkout Volume Spike")
    assert_true(alerts["Northstar Web Traffic Drop"].get("enabled") is True, "Traffic Drop alert must be enabled")
    assert_true(alerts["Checkout Volume Spike"].get("enabled") is False, "Checkout Spike alert must be disabled")

    rc_web = get_json(base_url, "/o", {"api_key": api_key, "app_id": web_id, "method": "remote-config"})
    rc_web_keys = {p.get("parameter_key") for p in rc_web.get("parameters", [])}
    assert_true({"checkout_banner_text", "enable_csv_export"}.issubset(rc_web_keys), f"Missing web RC keys: {rc_web_keys}")
    rc_mob = get_json(base_url, "/o", {"api_key": api_key, "app_id": mob_id, "method": "remote-config"})
    rc_mob_keys = {p.get("parameter_key") for p in rc_mob.get("parameters", [])}
    assert_true("min_supported_version" in rc_mob_keys, f"Missing mobile RC key: {rc_mob_keys}")

    print(
        f"==> Verified Countly seeded state: login->/dashboard=200, "
        f"{WEB_APP_NAME} (17 sessions/12 users/4 views/4 events/4 countries), "
        f"{MOBILE_APP_NAME} (8 sessions/6 users/3 views/2 events), "
        f"1 dashboard (3 widgets), 2 alerts, 3 remote-config keys, 2 members."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify Countly Community Edition seed")
    parser.add_argument("--url", default="http://localhost:8135")
    parser.add_argument("--admin-email", default="tester@example.com")
    parser.add_argument("--admin-password", default="TesterPass123!")
    args = parser.parse_args()
    verify_seeded_state(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
