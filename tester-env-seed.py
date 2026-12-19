#!/usr/bin/env python3
"""Deterministic seed script for Countly Community Edition."""

from __future__ import annotations

import argparse
import base64
import json
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any


WEB_APP_NAME = "Northstar Web"
WEB_APP_KEY = "northstarweb0000000000000000000000000001"
MOBILE_APP_NAME = "Northstar Mobile"
MOBILE_APP_KEY = "northstarmobile0000000000000000000000002"

ANALYST_EMAIL = "analyst@northstar.example"
ANALYST_NAME = "Maya Lin"
ANALYST_PASSWORD = "AnalystPass123!"

DASHBOARD_NAME = "Northstar Executive Overview"


def http_request(
    url: str,
    method: str = "GET",
    params: dict[str, Any] | None = None,
    form_data: dict[str, Any] | None = None,
    json_data: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 30,
) -> Any:
    req_headers = dict(headers or {})
    full_url = url
    if params:
        query = urllib.parse.urlencode(
            {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items()}
        )
        sep = "&" if "?" in full_url else "?"
        full_url = f"{full_url}{sep}{query}"

    body: bytes | None = None
    if json_data is not None:
        body = json.dumps(json_data).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    elif form_data is not None:
        encoded = urllib.parse.urlencode(
            {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in form_data.items()}
        )
        body = encoded.encode("utf-8")
        req_headers.setdefault("Content-Type", "application/x-www-form-urlencoded")

    req = urllib.request.Request(full_url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"{method} {full_url} failed with HTTP {exc.code}: {err_body}") from exc

    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def get_api_key(base_url: str, email: str, password: str) -> str:
    token = base64.b64encode(f"{email}:{password}".encode("utf-8")).decode("ascii")
    res = http_request(f"{base_url}/api-key", headers={"Authorization": f"Basic {token}"})
    api_key = str(res).strip()
    if not api_key or api_key == "-1":
        raise RuntimeError(f"Failed to retrieve api_key for {email}: {res!r}")
    return api_key


def run_mongosh(compose_project: str, compose_file: str, js_eval: str) -> str:
    cmd = [
        "docker",
        "compose",
        "-p",
        compose_project,
        "-f",
        compose_file,
        "exec",
        "-T",
        "mongodb",
        "mongosh",
        "countly",
        "--quiet",
        "--eval",
        js_eval,
    ]
    proc = subprocess.run(cmd, check=True, capture_output=True, text=True)
    return proc.stdout.strip()


def compute_anchors() -> dict[str, int]:
    now_dt = datetime.now(timezone.utc)
    start_today = datetime(now_dt.year, now_dt.month, now_dt.day, tzinfo=timezone.utc)
    now_ts = int(now_dt.timestamp())
    start_today_ts = int(start_today.timestamp())

    def day_ts(days_ago: int, hour: int = 14, minute: int = 0) -> int:
        if days_ago == 0:
            # Keep every "today" timestamp inside today's UTC calendar day and <= now_ts - 120.
            latest = max(start_today_ts + 30, now_ts - 120)
            span = max(0, latest - (start_today_ts + 30))
            offset = min(span, (hour * 3600 + minute * 60) % max(1, span + 1))
            return start_today_ts + 30 + offset
        target = start_today - timedelta(days=days_ago) + timedelta(hours=hour, minutes=minute)
        return int(target.timestamp())

    # Deterministic today slots spaced cleanly inside [start_today + 5, now_ts - 5]
    today_end = max(start_today_ts + 20, now_ts - 10)
    today_start = start_today_ts + 5
    today_span = max(1, today_end - today_start)

    def today_slot(idx: int, total: int = 8) -> int:
        return today_start + (today_span * idx) // total

    return {
        "d25": day_ts(25, 11, 15),
        "d14": day_ts(14, 13, 30),
        "d12": day_ts(12, 15, 45),
        "d5": day_ts(5, 10, 20),
        "d4": day_ts(4, 16, 10),
        "d2": day_ts(2, 12, 40),
        "d1": day_ts(1, 14, 0),
        "t0": today_slot(0),
        "t1": today_slot(1),
        "t2": today_slot(2),
        "t3": today_slot(3),
        "t4": today_slot(4),
        "t5": today_slot(5),
        "now": now_ts,
    }


def ingest_session(
    base_url: str,
    app_key: str,
    device_id: str,
    ts: int,
    duration_sec: int,
    country_code: str,
    metrics: dict[str, Any],
    events: list[dict[str, Any]],
) -> None:
    begin_params: dict[str, Any] = {
        "app_key": app_key,
        "device_id": device_id,
        "timestamp": ts,
        "begin_session": 1,
        "ignore_cooldown": 1,
        "country_code": country_code,
        "metrics": metrics,
    }
    res = http_request(f"{base_url}/i", params=begin_params)
    if not isinstance(res, dict) or res.get("result") != "Success":
        raise RuntimeError(f"begin_session failed for {device_id}: {res!r}")

    if events:
        stamped_events = []
        for idx, ev in enumerate(events):
            ev_copy = dict(ev)
            ev_copy["timestamp"] = (ts + 1 + idx) * 1000
            stamped_events.append(ev_copy)
        ev_res = http_request(
            f"{base_url}/i",
            method="POST",
            form_data={
                "app_key": app_key,
                "device_id": device_id,
                "timestamp": ts + 1,
                "events": stamped_events,
            },
        )
        if not isinstance(ev_res, dict) or ev_res.get("result") != "Success":
            raise RuntimeError(f"events ingest failed for {device_id}: {ev_res!r}")

    end_ts = min(ts + duration_sec, int(time.time()))
    end_res = http_request(
        f"{base_url}/i",
        params={
            "app_key": app_key,
            "device_id": device_id,
            "timestamp": end_ts,
            "end_session": 1,
            "session_duration": duration_sec,
        },
    )
    if not isinstance(end_res, dict) or end_res.get("result") != "Success":
        raise RuntimeError(f"end_session failed for {device_id}: {end_res!r}")


def build_web_sessions(anchors: dict[str, int]) -> list[dict[str, Any]]:
    # Chronological order so returning users (u01, u02, u03, u05, u10) preserve first_seen -> last_seen
    return [
        # 25 days ago: 2 sessions (u01, u02)
        {
            "device_id": "ns-web-u01",
            "ts": anchors["d25"],
            "dur": 240,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 45, "segmentation": {"name": "/home"}},
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/pricing", "visit": 1, "domain": "northstar.example"}},
                {"key": "page_cta_click", "count": 1, "segmentation": {"placement": "hero", "plan": "pro"}},
            ],
        },
        {
            "device_id": "ns-web-u02",
            "ts": anchors["d25"] + 300,
            "dur": 180,
            "cc": "GB",
            "metrics": {
                "_os": "Windows", "_os_version": "11", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Firefox", "_browser_version": "125",
                "_locale": "en-GB", "_store": "https://github.com/northstar",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 60, "segmentation": {"name": "/docs/getting-started", "visit": 1, "domain": "northstar.example"}},
                {"key": "signup_completed", "count": 1, "segmentation": {"method": "email", "tier": "starter"}},
            ],
        },
        # 12 days ago: 2 sessions (u03, u04)
        {
            "device_id": "ns-web-u03",
            "ts": anchors["d12"],
            "dur": 300,
            "cc": "DE",
            "metrics": {
                "_os": "Linux", "_os_version": "Ubuntu", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "de-DE", "_store": "https://news.ycombinator.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/docs/getting-started", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 90, "segmentation": {"name": "/pricing", "visit": 1, "domain": "northstar.example"}},
                {"key": "page_cta_click", "count": 1, "segmentation": {"placement": "pricing_table", "plan": "team"}},
            ],
        },
        {
            "device_id": "ns-web-u04",
            "ts": anchors["d12"] + 420,
            "dur": 420,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Safari", "_browser_version": "17",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 70, "segmentation": {"name": "/checkout", "visit": 1, "domain": "northstar.example"}},
                {"key": "checkout_completed", "count": 1, "sum": 149, "dur": 45, "segmentation": {"plan": "team", "currency": "USD"}},
            ],
        },
        # 5 days ago: 3 sessions (u01 returning, u05, u06)
        {
            "device_id": "ns-web-u01",
            "ts": anchors["d5"],
            "dur": 360,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/pricing", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 80, "segmentation": {"name": "/checkout", "visit": 1, "domain": "northstar.example"}},
                {"key": "checkout_completed", "count": 1, "sum": 49, "dur": 30, "segmentation": {"plan": "pro", "currency": "USD"}},
            ],
        },
        {
            "device_id": "ns-web-u05",
            "ts": anchors["d5"] + 180,
            "dur": 210,
            "cc": "CA",
            "metrics": {
                "_os": "Windows", "_os_version": "11", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Edge", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://docs.northstar.example",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "signup_completed", "count": 1, "segmentation": {"method": "sso", "tier": "pro"}},
                {"key": "report_exported", "count": 1, "dur": 12, "segmentation": {"format": "csv"}},
            ],
        },
        {
            "device_id": "ns-web-u06",
            "ts": anchors["d5"] + 360,
            "dur": 150,
            "cc": "GB",
            "metrics": {
                "_os": "iOS", "_os_version": "17.4", "_device": "iPhone 15", "_device_type": "phone",
                "_resolution": "390x844", "_browser": "Safari", "_browser_version": "17",
                "_locale": "en-GB", "_store": "https://news.ycombinator.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "page_cta_click", "count": 1, "segmentation": {"placement": "navbar", "plan": "pro"}},
            ],
        },
        # 2 days ago: 3 sessions (u02 returning, u07, u08)
        {
            "device_id": "ns-web-u02",
            "ts": anchors["d2"],
            "dur": 270,
            "cc": "GB",
            "metrics": {
                "_os": "Windows", "_os_version": "11", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Firefox", "_browser_version": "125",
                "_locale": "en-GB", "_store": "https://github.com/northstar",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/docs/getting-started", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "report_exported", "count": 1, "dur": 15, "segmentation": {"format": "json"}},
            ],
        },
        {
            "device_id": "ns-web-u07",
            "ts": anchors["d2"] + 200,
            "dur": 330,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 55, "segmentation": {"name": "/pricing", "visit": 1, "domain": "northstar.example"}},
                {"key": "signup_completed", "count": 1, "segmentation": {"method": "email", "tier": "pro"}},
            ],
        },
        {
            "device_id": "ns-web-u08",
            "ts": anchors["d2"] + 450,
            "dur": 390,
            "cc": "DE",
            "metrics": {
                "_os": "Linux", "_os_version": "Ubuntu", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Firefox", "_browser_version": "125",
                "_locale": "de-DE", "_store": "https://github.com/northstar",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/pricing", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 65, "segmentation": {"name": "/checkout", "visit": 1, "domain": "northstar.example"}},
                {"key": "checkout_completed", "count": 1, "sum": 149, "dur": 50, "segmentation": {"plan": "team", "currency": "USD"}},
            ],
        },
        # 1 day ago: 3 sessions (u03 returning, u09, u10)
        {
            "device_id": "ns-web-u03",
            "ts": anchors["d1"],
            "dur": 240,
            "cc": "DE",
            "metrics": {
                "_os": "Linux", "_os_version": "Ubuntu", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "de-DE", "_store": "https://news.ycombinator.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "report_exported", "count": 1, "dur": 10, "segmentation": {"format": "csv"}},
            ],
        },
        {
            "device_id": "ns-web-u09",
            "ts": anchors["d1"] + 250,
            "dur": 195,
            "cc": "US",
            "metrics": {
                "_os": "Windows", "_os_version": "11", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Edge", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "page_cta_click", "count": 1, "segmentation": {"placement": "hero", "plan": "pro"}},
            ],
        },
        {
            "device_id": "ns-web-u10",
            "ts": anchors["d1"] + 500,
            "dur": 260,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Safari", "_browser_version": "17",
                "_locale": "en-US", "_store": "https://docs.northstar.example",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/docs/getting-started", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "signup_completed", "count": 1, "segmentation": {"method": "sso", "tier": "starter"}},
            ],
        },
        # Today: 4 sessions (u05 returning, u10 returning, u11, u12)
        {
            "device_id": "ns-web-u05",
            "ts": anchors["t0"],
            "dur": 300,
            "cc": "CA",
            "metrics": {
                "_os": "Windows", "_os_version": "11", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1920x1080", "_browser": "Edge", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://docs.northstar.example",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 40, "segmentation": {"name": "/pricing", "visit": 1, "domain": "northstar.example"}},
                {"key": "report_exported", "count": 1, "dur": 18, "segmentation": {"format": "csv"}},
            ],
        },
        {
            "device_id": "ns-web-u10",
            "ts": anchors["t1"],
            "dur": 340,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Safari", "_browser_version": "17",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/pricing", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "[CLY]_view", "count": 1, "dur": 50, "segmentation": {"name": "/checkout", "visit": 1, "domain": "northstar.example"}},
                {"key": "checkout_completed", "count": 1, "sum": 49, "dur": 35, "segmentation": {"plan": "pro", "currency": "USD"}},
            ],
        },
        {
            "device_id": "ns-web-u11",
            "ts": anchors["t2"],
            "dur": 180,
            "cc": "US",
            "metrics": {
                "_os": "macOS", "_os_version": "14", "_device": "Desktop", "_device_type": "desktop",
                "_resolution": "1440x900", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "en-US", "_store": "https://google.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "page_cta_click", "count": 1, "segmentation": {"placement": "pricing_table", "plan": "team"}},
            ],
        },
        {
            "device_id": "ns-web-u12",
            "ts": anchors["t3"],
            "dur": 210,
            "cc": "GB",
            "metrics": {
                "_os": "Android", "_os_version": "14", "_device": "Pixel 8", "_device_type": "phone",
                "_resolution": "390x844", "_browser": "Chrome", "_browser_version": "124",
                "_locale": "en-GB", "_store": "https://news.ycombinator.com",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "/home", "visit": 1, "start": 1, "domain": "northstar.example"}},
                {"key": "signup_completed", "count": 1, "segmentation": {"method": "email", "tier": "pro"}},
            ],
        },
    ]


def build_mobile_sessions(anchors: dict[str, int]) -> list[dict[str, Any]]:
    return [
        # 14 days ago: 2 sessions (u01, u02)
        {
            "device_id": "ns-mob-u01",
            "ts": anchors["d14"],
            "dur": 240,
            "cc": "US",
            "metrics": {
                "_os": "iOS", "_os_version": "17.4", "_device": "iPhone 15", "_device_type": "phone",
                "_resolution": "1179x2556", "_carrier": "Verizon", "_app_version": "2.1.0", "_locale": "en-US",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "[CLY]_view", "count": 1, "dur": 40, "segmentation": {"name": "FeedScreen", "visit": 1}},
                {"key": "onboarding_step", "count": 1, "segmentation": {"step": "profile"}},
            ],
        },
        {
            "device_id": "ns-mob-u02",
            "ts": anchors["d14"] + 200,
            "dur": 180,
            "cc": "GB",
            "metrics": {
                "_os": "Android", "_os_version": "14", "_device": "Pixel 8", "_device_type": "phone",
                "_resolution": "1080x2400", "_carrier": "Vodafone", "_app_version": "2.1.0", "_locale": "en-GB",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "item_bookmarked", "count": 1, "segmentation": {"category": "articles"}},
            ],
        },
        # 4 days ago: 2 sessions (u03, u04)
        {
            "device_id": "ns-mob-u03",
            "ts": anchors["d4"],
            "dur": 200,
            "cc": "US",
            "metrics": {
                "_os": "Android", "_os_version": "14", "_device": "Galaxy S24", "_device_type": "phone",
                "_resolution": "1080x2340", "_carrier": "T-Mobile", "_app_version": "2.2.0", "_locale": "en-US",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "[CLY]_view", "count": 1, "dur": 30, "segmentation": {"name": "SettingsScreen", "visit": 1}},
                {"key": "onboarding_step", "count": 1, "segmentation": {"step": "notifications"}},
            ],
        },
        {
            "device_id": "ns-mob-u04",
            "ts": anchors["d4"] + 240,
            "dur": 160,
            "cc": "JP",
            "metrics": {
                "_os": "iOS", "_os_version": "17.4", "_device": "iPhone 15", "_device_type": "phone",
                "_resolution": "1179x2556", "_carrier": "SoftBank", "_app_version": "2.2.0", "_locale": "ja-JP",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "FeedScreen", "visit": 1, "start": 1}},
                {"key": "item_bookmarked", "count": 1, "segmentation": {"category": "guides"}},
            ],
        },
        # 1 day ago: 2 sessions (u01 returning, u05)
        {
            "device_id": "ns-mob-u01",
            "ts": anchors["d1"],
            "dur": 220,
            "cc": "US",
            "metrics": {
                "_os": "iOS", "_os_version": "17.4", "_device": "iPhone 15", "_device_type": "phone",
                "_resolution": "1179x2556", "_carrier": "Verizon", "_app_version": "2.2.0", "_locale": "en-US",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "item_bookmarked", "count": 1, "segmentation": {"category": "articles"}},
            ],
        },
        {
            "device_id": "ns-mob-u05",
            "ts": anchors["d1"] + 300,
            "dur": 140,
            "cc": "US",
            "metrics": {
                "_os": "Android", "_os_version": "14", "_device": "Pixel 8", "_device_type": "phone",
                "_resolution": "1080x2400", "_carrier": "T-Mobile", "_app_version": "2.2.0", "_locale": "en-US",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "onboarding_step", "count": 1, "segmentation": {"step": "profile"}},
            ],
        },
        # Today: 2 sessions (u02 returning, u06)
        {
            "device_id": "ns-mob-u02",
            "ts": anchors["t4"],
            "dur": 260,
            "cc": "GB",
            "metrics": {
                "_os": "Android", "_os_version": "14", "_device": "Pixel 8", "_device_type": "phone",
                "_resolution": "1080x2400", "_carrier": "Vodafone", "_app_version": "2.2.0", "_locale": "en-GB",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "[CLY]_view", "count": 1, "dur": 45, "segmentation": {"name": "FeedScreen", "visit": 1}},
                {"key": "item_bookmarked", "count": 1, "segmentation": {"category": "guides"}},
            ],
        },
        {
            "device_id": "ns-mob-u06",
            "ts": anchors["t5"],
            "dur": 190,
            "cc": "US",
            "metrics": {
                "_os": "iOS", "_os_version": "17.4", "_device": "iPhone 15", "_device_type": "phone",
                "_resolution": "1179x2556", "_carrier": "Verizon", "_app_version": "2.2.0", "_locale": "en-US",
            },
            "events": [
                {"key": "[CLY]_view", "count": 1, "segmentation": {"name": "HomeScreen", "visit": 1, "start": 1}},
                {"key": "onboarding_step", "count": 1, "segmentation": {"step": "notifications"}},
            ],
        },
    ]


def wait_for_batcher_flush(
    compose_project: str,
    compose_file: str,
    web_app_id: str,
    mobile_app_id: str,
    timeout_sec: int = 30,
) -> None:
    deadline = time.time() + timeout_sec
    js = (
        f"JSON.stringify({{"
        f"webUsers: db.getCollection('app_users{web_app_id}').countDocuments(),"
        f"mobUsers: db.getCollection('app_users{mobile_app_id}').countDocuments(),"
        f"webEvents: db.events.countDocuments({{_id: ObjectId({json.dumps(web_app_id)})}}),"
        f"mobEvents: db.events.countDocuments({{_id: ObjectId({json.dumps(mobile_app_id)})}}),"
        f"webEventRows: db.events_data.countDocuments({{_id: {{$regex: {json.dumps('^' + web_app_id)}}}}}),"
        f"mobEventRows: db.events_data.countDocuments({{_id: {{$regex: {json.dumps('^' + mobile_app_id)}}}}})"
        f"}})"
    )
    while time.time() < deadline:
        out = run_mongosh(compose_project, compose_file, js)
        counts = json.loads(out)
        if (
            counts.get("webUsers", 0) >= 12
            and counts.get("mobUsers", 0) >= 6
            and counts.get("webEvents", 0) >= 1
            and counts.get("mobEvents", 0) >= 1
            and counts.get("webEventRows", 0) >= 4
            and counts.get("mobEventRows", 0) >= 2
        ):
            # Give WriteBatcher one extra moment if last session is still flushing
            time.sleep(1.5)
            return
        time.sleep(1.5)
    raise RuntimeError(f"Timed out waiting for Countly batcher flush: {out}")


def seed_workspace(args: argparse.Namespace) -> None:
    base_url = args.url.rstrip("/")
    api_key = get_api_key(base_url, args.admin_email, args.admin_password)

    apps_resp = http_request(f"{base_url}/o/apps/all", params={"api_key": api_key})
    admin_apps = apps_resp.get("admin_of", {})
    by_name = {app["name"]: app for app in admin_apps.values()}

    # If left over from browser smoke check, remove Smoke App before seeding
    smoke_app = by_name.get("Smoke App")
    if smoke_app and WEB_APP_NAME not in by_name:
        http_request(
            f"{base_url}/i/apps/delete",
            params={"api_key": api_key, "args": {"app_id": smoke_app["_id"]}},
        )
        apps_resp = http_request(f"{base_url}/o/apps/all", params={"api_key": api_key})
        admin_apps = apps_resp.get("admin_of", {})
        by_name = {app["name"]: app for app in admin_apps.values()}

    web_app = by_name.get(WEB_APP_NAME)
    mobile_app = by_name.get(MOBILE_APP_NAME)

    already_seeded = False
    if web_app and mobile_app:
        dash = http_request(
            f"{base_url}/o/analytics/dashboard",
            params={"api_key": api_key, "app_id": web_app["_id"]},
        )
        total_30d = dash.get("30days", {}).get("dashboard", {}).get("total_sessions", {}).get("total", 0)
        if total_30d >= 17:
            already_seeded = True

    if not web_app:
        web_app = http_request(
            f"{base_url}/i/apps/create",
            params={
                "api_key": api_key,
                "args": {
                    "name": WEB_APP_NAME,
                    "type": "web",
                    "timezone": "UTC",
                    "country": "US",
                    "category": "6",
                    "key": WEB_APP_KEY,
                    "app_domain": "https://northstar.example",
                    "description": "Primary marketing site and SaaS web application",
                },
            },
        )
    if not mobile_app:
        mobile_app = http_request(
            f"{base_url}/i/apps/create",
            params={
                "api_key": api_key,
                "args": {
                    "name": MOBILE_APP_NAME,
                    "type": "mobile",
                    "timezone": "UTC",
                    "country": "US",
                    "category": "6",
                    "key": MOBILE_APP_KEY,
                    "description": "Northstar iOS and Android companion app",
                },
            },
        )

    web_id = str(web_app["_id"])
    mobile_id = str(mobile_app["_id"])

    # Ensure admin onboarding/newsletter state is dismissed and Northstar Web is active
    users_resp = http_request(f"{base_url}/o/users/all", params={"api_key": api_key})
    admin_user = next(
        (u for u in users_resp.values() if u.get("email") == args.admin_email), None
    )
    if not admin_user:
        raise RuntimeError(f"Admin user {args.admin_email} not found in /o/users/all")

    http_request(
        f"{base_url}/i/users/update",
        params={
            "api_key": api_key,
            "args": {"user_id": admin_user["_id"], "subscribe_newsletter": False},
        },
    )

    analyst_user = next(
        (u for u in users_resp.values() if u.get("email") == ANALYST_EMAIL), None
    )
    if not analyst_user:
        created_res = http_request(
            f"{base_url}/i/users/create",
            params={
                "api_key": api_key,
                "args": {
                    "full_name": ANALYST_NAME,
                    "username": ANALYST_EMAIL,
                    "email": ANALYST_EMAIL,
                    "password": ANALYST_PASSWORD,
                    "lang": "en",
                    "global_admin": False,
                    "user_of": [web_id],
                    "admin_of": [mobile_id],
                },
            },
        )
        users_resp = http_request(f"{base_url}/o/users/all", params={"api_key": api_key})
        analyst_user = next(
            (u for u in users_resp.values() if u.get("email") == ANALYST_EMAIL), None
        )
        if not analyst_user:
            raise RuntimeError(f"Failed creating analyst user: {created_res!r}")

    http_request(
        f"{base_url}/i/users/update",
        params={
            "api_key": api_key,
            "args": {"user_id": analyst_user["_id"], "subscribe_newsletter": False},
        },
    )

    # Set active_app_id and high session_count so login lands cleanly on populated Home without quickstart overlay
    run_mongosh(
        args.compose_project,
        args.compose_file,
        (
            f"db.members.updateOne({{email: {json.dumps(args.admin_email)}}}, "
            f"{{$set: {{active_app_id: {json.dumps(web_id)}, subscribe_newsletter: false, session_count: 10}}}});"
            f"db.members.updateOne({{email: {json.dumps(ANALYST_EMAIL)}}}, "
            f"{{$set: {{active_app_id: {json.dumps(web_id)}, subscribe_newsletter: false, session_count: 10, password_changed: 1700000000}}}});"
        ),
    )

    if not already_seeded:
        anchors = compute_anchors()
        for sess in build_web_sessions(anchors):
            ingest_session(
                base_url,
                WEB_APP_KEY,
                sess["device_id"],
                sess["ts"],
                sess["dur"],
                sess["cc"],
                sess["metrics"],
                sess["events"],
            )
        for sess in build_mobile_sessions(anchors):
            ingest_session(
                base_url,
                MOBILE_APP_KEY,
                sess["device_id"],
                sess["ts"],
                sess["dur"],
                sess["cc"],
                sess["metrics"],
                sess["events"],
            )
        # Wait for WriteBatcher (10s period) via direct MongoDB check so ReadBatcher is not warmed prematurely
        wait_for_batcher_flush(args.compose_project, args.compose_file, web_id, mobile_id)

    # Custom Dashboard + 3 widgets (idempotent check by name)
    dashboards = http_request(f"{base_url}/o/dashboards/all", params={"api_key": api_key})
    existing_dash = next((d for d in dashboards if d.get("name") == DASHBOARD_NAME), None)
    if not existing_dash:
        dash_id = http_request(
            f"{base_url}/i/dashboards/create",
            params={"api_key": api_key, "name": DASHBOARD_NAME, "share_with": "all-users", "theme": 1},
        )
        dash_id = str(dash_id)
        widgets = [
            {
                "widget_type": "analytics",
                "feature": "core",
                "title": "Web Sessions (30d)",
                "apps": [web_id],
                "app_count": "single",
                "data_type": "session",
                "metrics": ["t"],
                "visualization": "number",
                "custom_period": "30days",
                "position": [0, 0],
                "size": [4, 2],
            },
            {
                "widget_type": "analytics",
                "feature": "core",
                "title": "Active Users Trend",
                "apps": [web_id],
                "app_count": "single",
                "data_type": "session",
                "metrics": ["u", "n"],
                "visualization": "time-series",
                "custom_period": "7days",
                "position": [4, 0],
                "size": [8, 4],
            },
            {
                "widget_type": "note",
                "feature": "core",
                "title": "Northstar Q4 KPIs",
                "apps": "*",
                "contenthtml": "Baseline workspace tracking Northstar Web and Northstar Mobile acquisition, checkout conversions, and retention.",
                "position": [0, 2],
                "size": [4, 2],
            },
        ]
        for w in widgets:
            http_request(
                f"{base_url}/i/dashboards/add-widget",
                params={"api_key": api_key, "dashboard_id": dash_id, "widget": w},
            )

    # Alerts (idempotent check by alertName)
    alerts_resp = http_request(f"{base_url}/o/alert/list", params={"api_key": api_key})
    alerts_list = alerts_resp.get("alertsList", []) if isinstance(alerts_resp, dict) else (alerts_resp if isinstance(alerts_resp, list) else [])
    existing_alerts = {a.get("alertName") for a in alerts_list}
    alert_specs = [
        {
            "alertName": "Northstar Web Traffic Drop",
            "alertDataType": "sessions",
            "alertDataSubType": "# of sessions",
            "alertDataSubType2": None,
            "compareType": "decreased",
            "compareValue": "25",
            "compareDescribe": "# of sessions decreased by at least 25%",
            "selectedApps": [web_id],
            "period": "daily",
            "alertBy": "email",
            "alertValues": ["ops@northstar.example"],
            "allGroups": [],
            "enabled": True,
        },
        {
            "alertName": "Checkout Volume Spike",
            "alertDataType": "events",
            "alertDataSubType": "count",
            "alertDataSubType2": "checkout_completed",
            "compareType": "increased",
            "compareValue": "40",
            "compareDescribe": "count increased by at least 40%",
            "selectedApps": [web_id],
            "period": "daily",
            "alertBy": "email",
            "alertValues": ["ops@northstar.example"],
            "allGroups": [],
            "enabled": False,
        },
    ]
    for alert in alert_specs:
        if alert["alertName"] not in existing_alerts:
            http_request(
                f"{base_url}/i/alert/save",
                params={"api_key": api_key, "app_id": web_id, "alert_config": alert},
            )

    # Remote Config parameters (idempotent check by parameter_key)
    rc_web = http_request(
        f"{base_url}/o", params={"api_key": api_key, "app_id": web_id, "method": "remote-config"}
    )
    existing_web_rc = {p.get("parameter_key") for p in rc_web.get("parameters", [])}
    for param in [
        {
            "parameter_key": "checkout_banner_text",
            "default_value": "Free 14-day team trial",
            "description": "Hero banner copy for pricing and checkout",
            "conditions": [],
            "status": "Running",
            "expiry_dttm": None,
        },
        {
            "parameter_key": "enable_csv_export",
            "default_value": True,
            "description": "Toggle CSV export button in analytics tables",
            "conditions": [],
            "status": "Running",
            "expiry_dttm": None,
        },
    ]:
        if param["parameter_key"] not in existing_web_rc:
            http_request(
                f"{base_url}/i/remote-config/add-parameter",
                method="POST",
                json_data={
                    "api_key": api_key,
                    "app_id": web_id,
                    "app_key": WEB_APP_KEY,
                    "parameter": json.dumps(param),
                },
            )

    rc_mob = http_request(
        f"{base_url}/o", params={"api_key": api_key, "app_id": mobile_id, "method": "remote-config"}
    )
    existing_mob_rc = {p.get("parameter_key") for p in rc_mob.get("parameters", [])}
    mob_param = {
        "parameter_key": "min_supported_version",
        "default_value": "2.1.0",
        "description": "Minimum supported mobile app version",
        "conditions": [],
        "status": "Running",
        "expiry_dttm": None,
    }
    if mob_param["parameter_key"] not in existing_mob_rc:
        http_request(
            f"{base_url}/i/remote-config/add-parameter",
            method="POST",
            json_data={
                "api_key": api_key,
                "app_id": mobile_id,
                "app_key": MOBILE_APP_KEY,
                "parameter": json.dumps(mob_param),
            },
        )

    print(
        f"==> Seeded Countly workspace: '{WEB_APP_NAME}' ({web_id}) + '{MOBILE_APP_NAME}' ({mobile_id}), "
        f"dashboard '{DASHBOARD_NAME}', 2 alerts, 3 remote-config keys, 2 members."
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed Countly Community Edition")
    parser.add_argument("--url", default="http://localhost:8135")
    parser.add_argument("--compose-project", required=True)
    parser.add_argument("--compose-file", required=True)
    parser.add_argument("--admin-email", default="tester@example.com")
    parser.add_argument("--admin-password", default="TesterPass123!")
    args = parser.parse_args()
    seed_workspace(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
