#!/usr/bin/env python3
"""Render a private Google Calendar agenda and publish only its PNG."""

from __future__ import annotations

import base64
import os
import textwrap
from datetime import date, datetime, time, timedelta
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import requests
from PIL import Image, ImageDraw, ImageFont
from dotenv import load_dotenv

load_dotenv(".env", override=True)


GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_API = "https://www.googleapis.com/calendar/v3"
GITHUB_API = "https://api.github.com"

TIMEZONE = ZoneInfo(os.getenv("CALENDAR_TIMEZONE", "Asia/Kolkata"))
PERSONAL_CALENDAR = os.getenv("GOOGLE_PERSONAL_CALENDAR_ID", "primary")
WORK_CALENDAR = os.getenv("GOOGLE_WORK_CALENDAR_ID")

WIDTH = int(os.getenv("CALENDAR_WIDTH", "1072"))
HEIGHT = int(os.getenv("CALENDAR_HEIGHT", "1448"))
OUTPUT = Path(os.getenv("CALENDAR_OUTPUT", "calendar-output/calendar.png"))

INK = (0, 0, 0)
MUTED = (95, 95, 95)
LIGHT = (225, 225, 225)
PALE = (242, 242, 242)
WHITE = (255, 255, 255)


def api_json(method, url, *, headers=None, params=None, json_body=None, data=None):
    response = requests.request(
        method,
        url,
        headers=headers,
        params=params,
        json=json_body,
        data=data,
        timeout=30,
    )
    if not response.ok:
        print("Google OAuth response:", response.text)
        raise RuntimeError(
            f"Google OAuth token refresh failed: "
            f"HTTP {response.status_code}: {response.text}"
        )
    return response.json()



def get_access_token():
    client_id = (
        os.getenv("GCLOUD_PERSONAL_APP_CLIENT_ID")
        or os.getenv("GOOGLE_OAUTH_CLIENT_ID")
    )
    client_secret = (
        os.getenv("GCLOUD_PERSONAL_APP_CLIENT_SECRET")
        or os.getenv("GOOGLE_OAUTH_CLIENT_SECRET")
    )
    refresh_token = os.getenv("GOOGLE_CALENDAR_REFRESH_TOKEN")

    missing = [
        name for name, value in [
            ("Google OAuth client ID", client_id),
            ("Google OAuth client secret", client_secret),
            ("Google Calendar refresh token", refresh_token),
        ]
        if not value
    ]
    if missing:
        raise RuntimeError(f"Missing environment variables: {', '.join(missing)}")

    response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )

    if not response.ok:
        raise RuntimeError(
            f"Google OAuth token refresh failed: "
            f"HTTP {response.status_code}: {response.text}"
        )

    return response.json()["access_token"]


def iso(dt):
    return dt.isoformat()


def week_bounds():
    today = datetime.now(TIMEZONE).date()
    monday = today - timedelta(days=today.weekday())
    start = datetime.combine(monday, time.min, TIMEZONE)
    end = start + timedelta(days=7)
    return monday, start, end


def google_headers(token):
    return {
        "Authorization": f"Bearer {token}",
        "Accept": "application/json",
    }


def fetch_personal_events(token, start, end):
    calendar_id = quote(PERSONAL_CALENDAR, safe="")
    payload = api_json(
        "GET",
        f"{GOOGLE_API}/calendars/{calendar_id}/events",
        headers=google_headers(token),
        params={
            "timeMin": iso(start),
            "timeMax": iso(end),
            "singleEvents": "true",
            "orderBy": "startTime",
            "showDeleted": "false",
            "maxResults": 2500,
        },
    )
    return [
        event for event in payload.get("items", [])
        if event.get("status") != "cancelled"
    ]


def fetch_work_busy(token, start, end):
    # FreeBusy returns only busy intervals, never event metadata.
    payload = api_json(
        "POST",
        f"{GOOGLE_API}/freeBusy",
        headers=google_headers(token),
        json_body={
            "timeMin": iso(start),
            "timeMax": iso(end),
            "timeZone": str(TIMEZONE),
            "items": [{"id": WORK_CALENDAR}],
        },
    )

    calendar = payload.get("calendars", {}).get(WORK_CALENDAR, {})
    if calendar.get("errors"):
        raise RuntimeError("Google FreeBusy could not access the work calendar")

    return calendar.get("busy", [])


def parse_datetime(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(TIMEZONE)


def event_interval(event):
    start = event["start"]
    end = event["end"]

    if "date" in start:
        return (
            date.fromisoformat(start["date"]),
            date.fromisoformat(end["date"]),
            True,
        )

    return (
        parse_datetime(start["dateTime"]),
        parse_datetime(end["dateTime"]),
        False,
    )

def as_date(value):
    return value.date() if isinstance(value, datetime) else value

def day_event_label(event, day):
    start, end, all_day = event_interval(event)

    if all_day:
        if as_date(start) <= day < as_date(end):
            return "All day"
        return None

    day_start = datetime.combine(day, time.min, TIMEZONE)
    day_end = day_start + timedelta(days=1)

    if start >= day_end or end <= day_start:
        return None

    if as_date(start) < day:
        start_label = "Until"
        start_time = None
    else:
        start_label = ""
        start_time = start.strftime("%H:%M")

    if as_date(end) > day:
        end_label = "Continues"
    else:
        end_label = end.strftime("%H:%M")

    if start_time and end_label != "Continues":
        return f"{start_time}–{end_label}"
    if start_time:
        return f"From {start_time}"
    if end_label != "Continues":
        return f"Until {end_label}"
    return "Continues"


def build_agenda(personal_events, work_busy, monday):
    agenda = {monday + timedelta(days=i): [] for i in range(7)}

    for event in personal_events:
        start, end, all_day = event_interval(event)
        title = event.get("summary") or "(Untitled event)"

        for day in agenda:
            label = day_event_label(event, day)
            if label:
                sort_time = (
                    datetime.combine(day, time.min, TIMEZONE)
                    if all_day else
                    max(start, datetime.combine(day, time.min, TIMEZONE))
                )
                agenda[day].append({
                    "title": title,
                    "time": label,
                    "sort": sort_time,
                    "kind": "personal",
                })

    for interval in work_busy:
        start = parse_datetime(interval["start"])
        end = parse_datetime(interval["end"])

        for day in agenda:
            day_start = datetime.combine(day, time.min, TIMEZONE)
            day_end = day_start + timedelta(days=1)

            if start >= day_end or end <= day_start:
                continue

            if start.date() < day:
                label = "Until " + end.strftime("%H:%M")
            elif end.date() > day:
                label = "From " + start.strftime("%H:%M")
            else:
                label = start.strftime("%H:%M") + "–" + end.strftime("%H:%M")

            agenda[day].append({
                "title": "Work · Busy",
                "time": label,
                "sort": max(start, day_start),
                "kind": "work",
            })

    for events in agenda.values():
        events.sort(key=lambda item: (item["sort"], item["kind"]))

    return agenda


def load_font(size, bold=False):
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
        if bold else
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    )

    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)

    return ImageFont.load_default()


def truncate(draw, text, font, max_width):
    text = str(text).replace("\n", " ")
    if draw.textlength(text, font=font) <= max_width:
        return text

    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]

    return text.rstrip() + "…"


def render(agenda, monday):
    image = Image.new("RGB", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(image)

    title_font = load_font(48, bold=True)
    subtitle_font = load_font(22)
    day_font = load_font(25, bold=True)
    date_font = load_font(42, bold=True)
    event_font = load_font(23)
    small_font = load_font(18)

    today = datetime.now(TIMEZONE).date()
    sunday = monday + timedelta(days=6)

    margin = 52
    header_bottom = 166
    footer_height = 48
    row_height = (HEIGHT - header_bottom - footer_height) / 7

    draw.text((margin, 38), "CALENDAR", font=title_font, fill=INK)

    updated = datetime.now(TIMEZONE).strftime("Updated %d %b · %H:%M")
    updated_width = draw.textlength(updated, font=small_font)
    draw.text(
        (WIDTH - margin - updated_width, 62),
        updated,
        font=small_font,
        fill=MUTED,
    )

    date_range = (
        f"{monday.strftime('%d %b')} – {sunday.strftime('%d %b %Y')}"
        f"  ·  {TIMEZONE.key}"
    )
    draw.text((margin, 108), date_range, font=subtitle_font, fill=MUTED)
    draw.line((margin, header_bottom - 8, WIDTH - margin, header_bottom - 8),
              fill=INK, width=3)

    event_x = 260
    event_width = WIDTH - margin - event_x

    for index in range(7):
        day = monday + timedelta(days=index)
        y = int(header_bottom + index * row_height)
        bottom = int(header_bottom + (index + 1) * row_height)

        if day == today:
            draw.rectangle(
                (margin - 10, y + 5, WIDTH - margin + 10, bottom - 5),
                fill=PALE,
            )
            draw.rectangle(
                (margin - 10, y + 5, margin - 3, bottom - 5),
                fill=INK,
            )

        draw.text(
            (margin + 8, y + 22),
            day.strftime("%A").upper(),
            font=day_font,
            fill=INK,
        )
        draw.text(
            (margin + 8, y + 58),
            day.strftime("%d"),
            font=date_font,
            fill=INK,
        )

        if day == today:
            draw.text(
                (margin + 10, y + 116),
                "TODAY",
                font=small_font,
                fill=MUTED,
            )

        events = agenda[day]
        line_y = y + 20
        line_height = 34
        visible = events[:4]

        if not visible:
            draw.text(
                (event_x, line_y + 5),
                "No events",
                font=event_font,
                fill=MUTED,
            )
        else:
            for event in visible:
                label = f"{event['time']}   {event['title']}"
                label = truncate(draw, label, event_font, event_width - 24)

                if event["kind"] == "work":
                    draw.rounded_rectangle(
                        (event_x - 10, line_y, WIDTH - margin, line_y + 30),
                        radius=5,
                        fill=LIGHT,
                    )

                draw.text(
                    (event_x, line_y + 2),
                    label,
                    font=event_font,
                    fill=INK,
                )
                line_y += line_height

        if len(events) > 4:
            draw.text(
                (event_x, line_y + 1),
                f"+ {len(events) - 4} more",
                font=small_font,
                fill=MUTED,
            )

        if index < 6:
            draw.line(
                (margin, bottom, WIDTH - margin, bottom),
                fill=LIGHT,
                width=2,
            )

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(OUTPUT, format="PNG", optimize=True)


def publish():
    token = os.environ["PRIVATE_REPO_TOKEN"]
    repository = os.getenv(
        "CALENDAR_DESTINATION_REPO",
        "Satvik2101/kindle-hub-private",
    )
    path = "calendar.png"
    url = f"{GITHUB_API}/repos/{repository}/contents/{path}"

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    image_bytes = OUTPUT.read_bytes()
    encoded = base64.b64encode(image_bytes).decode("ascii")

    existing = requests.get(url, headers=headers, timeout=30)
    sha = None

    if existing.status_code == 200:
        current = existing.json()
        sha = current.get("sha")
        current_bytes = base64.b64decode(current["content"])

        if current_bytes == image_bytes:
            print("Calendar image unchanged; no commit needed.")
            return
    elif existing.status_code != 404:
        raise RuntimeError(
            f"Private repository lookup failed: HTTP {existing.status_code}"
        )

    body = {
        "message": "Update private calendar image",
        "content": encoded,
    }
    if sha:
        body["sha"] = sha

    response = requests.put(url, headers=headers, json=body, timeout=60)
    if not response.ok:
        raise RuntimeError(
            f"Private calendar publishing failed: HTTP {response.status_code}"
        )

    print("Published calendar.png to the private repository.")


def main():
    monday, start, end = week_bounds()
    token = get_access_token()

    personal = fetch_personal_events(token, start, end)
    work = work = fetch_work_busy(token, start, end) if WORK_CALENDAR else []

    agenda = build_agenda(personal, work, monday)
    render(agenda, monday)

    print(f"Rendered calendar image: {OUTPUT}")

    if os.getenv("CALENDAR_RENDER_ONLY") == "1":
        return

    publish()


if __name__ == "__main__":
    main()
