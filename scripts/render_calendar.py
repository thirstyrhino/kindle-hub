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
DAY_OUTPUT = Path(
    os.getenv("CALENDAR_DAY_OUTPUT", "calendar-output/calendar-day.png")
)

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


def publish_file(local_path, remote_path, headers, repository):
    url = f"{GITHUB_API}/repos/{repository}/contents/{remote_path}"

    image_bytes = local_path.read_bytes()
    encoded = base64.b64encode(image_bytes).decode("ascii")

    existing = requests.get(url, headers=headers, timeout=30)
    sha = None

    if existing.status_code == 200:
        current = existing.json()
        sha = current.get("sha")
        current_bytes = base64.b64decode(current["content"])

        if current_bytes == image_bytes:
            print(f"{remote_path} unchanged; no commit needed.")
            return

    elif existing.status_code != 404:
        raise RuntimeError(
            f"Private repository lookup failed for {remote_path}: "
            f"HTTP {existing.status_code}"
        )

    body = {
        "message": f"Update {remote_path}",
        "content": encoded,
    }
    if sha:
        body["sha"] = sha

    response = requests.put(url, headers=headers, json=body, timeout=60)
    if not response.ok:
        raise RuntimeError(
            f"Publishing {remote_path} failed: HTTP {response.status_code}"
        )

    print(f"Published {remote_path}.")


def publish():
    token = os.environ["PRIVATE_REPO_TOKEN"]
    repository = os.getenv(
        "CALENDAR_DESTINATION_REPO",
        "Satvik2101/kindle-hub-private",
    )

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }

    publish_file(OUTPUT, "calendar.png", headers, repository)
    publish_file(DAY_OUTPUT, "calendar-day.png", headers, repository)


def build_day_events(personal_events, work_busy, day):
    """Build one day's events, preserving actual start/end times."""
    day_start = datetime.combine(day, time.min, TIMEZONE)
    day_end = day_start + timedelta(days=1)

    all_day = []
    timed = []

    for event in personal_events:
        start, end, is_all_day = event_interval(event)
        title = event.get("summary") or "(Untitled event)"

        if is_all_day:
            if start <= day < end:
                all_day.append({
                    "title": title,
                    "kind": "personal",
                })
            continue

        if start >= day_end or end <= day_start:
            continue

        timed.append({
            "title": title,
            "start": max(start, day_start),
            "end": min(end, day_end),
            "kind": "personal",
        })

    for interval in work_busy:
        start = parse_datetime(interval["start"])
        end = parse_datetime(interval["end"])

        if start >= day_end or end <= day_start:
            continue

        timed.append({
            "title": "Work · Busy",
            "start": max(start, day_start),
            "end": min(end, day_end),
            "kind": "work",
        })

    timed.sort(key=lambda event: (event["start"], event["end"]))
    return all_day, timed


def assign_event_columns(events):
    """Assign side-by-side columns to events that overlap."""
    clusters = []
    current_cluster = []
    cluster_end = None

    for event in events:
        if current_cluster and event["start"] >= cluster_end:
            clusters.append(current_cluster)
            current_cluster = []
            cluster_end = None

        current_cluster.append(event)
        cluster_end = (
            event["end"] if cluster_end is None
            else max(cluster_end, event["end"])
        )

    if current_cluster:
        clusters.append(current_cluster)

    for cluster in clusters:
        lane_ends = []

        for event in cluster:
            lane = next(
                (
                    index for index, lane_end in enumerate(lane_ends)
                    if lane_end <= event["start"]
                ),
                len(lane_ends),
            )

            if lane == len(lane_ends):
                lane_ends.append(event["end"])
            else:
                lane_ends[lane] = event["end"]

            event["lane"] = lane

        lane_count = len(lane_ends)
        for event in cluster:
            event["lane_count"] = lane_count


def render_day(personal_events, work_busy, day):
    all_day, events = build_day_events(
        personal_events, work_busy, day
    )
    assign_event_columns(events)

    image = Image.new("RGB", (WIDTH, HEIGHT), WHITE)
    draw = ImageDraw.Draw(image)

    title_font = load_font(48, bold=True)
    subtitle_font = load_font(23)
    hour_font = load_font(17)
    event_font = load_font(17, bold=True)
    event_time_font = load_font(14)
    small_font = load_font(18)

    now = datetime.now(TIMEZONE)
    today = now.date() == day

    margin = 52
    left = 135
    right = WIDTH - margin
    timeline_top = 250 + min(len(all_day), 4) * 34
    timeline_bottom = HEIGHT - 100
    timeline_height = timeline_bottom - timeline_top
    pixels_per_hour = timeline_height / 24

    def y_for(value):
        minutes = value.hour * 60 + value.minute
        return timeline_top + (minutes / 60) * pixels_per_hour

    # Header
    draw.text((margin, 38), "DAILY CALENDAR", font=title_font, fill=INK)

    updated = now.strftime("Updated %d %b · %H:%M")
    updated_width = draw.textlength(updated, font=small_font)
    draw.text(
        (WIDTH - margin - updated_width, 62),
        updated,
        font=small_font,
        fill=MUTED,
    )

    date_label = day.strftime("%A, %d %B %Y")
    draw.text((margin, 112), date_label, font=subtitle_font, fill=MUTED)

    draw.line(
        (margin, 165, right, 165),
        fill=INK,
        width=3,
    )

    # All-day events
    if all_day:
        draw.text(
            (margin, 188),
            "ALL DAY",
            font=small_font,
            fill=MUTED,
        )

        for index, event in enumerate(all_day[:4]):
            y = 218 + index * 34
            label = truncate(
                draw,
                event["title"],
                event_font,
                right - left - 20,
            )
            draw.rounded_rectangle(
                (left, y, right, y + 29),
                radius=5,
                fill=PALE,
            )
            draw.text((left + 10, y + 4), label, font=event_font, fill=INK)

        if len(all_day) > 4:
            y = 218 + 4 * 34
            draw.text(
                (left, y),
                f"+ {len(all_day) - 4} more all-day events",
                font=small_font,
                fill=MUTED,
            )

    # Hour grid and labels
    for hour in range(25):
        y = timeline_top + hour * pixels_per_hour

        if hour < 24:
            label = f"{hour:02d}:00"
            draw.text(
                (margin, y - 10),
                label,
                font=hour_font,
                fill=MUTED,
            )

        draw.line(
            (left, y, right, y),
            fill=LIGHT if hour % 6 else MUTED,
            width=2 if hour % 6 == 0 else 1,
        )

    # Events, with overlapping events placed side by side
    gap = 5
    total_width = right - left

    for event in events:
        top = y_for(event["start"])
        bottom = y_for(event["end"])

        x_width = total_width / event["lane_count"]
        x1 = left + event["lane"] * x_width + gap
        x2 = left + (event["lane"] + 1) * x_width - gap

        y1 = int(top + 2)
        y2 = max(int(bottom - 2), y1 + 5)

        fill = LIGHT if event["kind"] == "work" else PALE

        draw.rounded_rectangle(
            (int(x1), y1, int(x2), y2),
            radius=5,
            fill=fill,
            outline=INK,
            width=1,
        )

        available_width = max(20, x2 - x1 - 16)
        duration_minutes = (
            event["end"] - event["start"]
        ).total_seconds() / 60

        title = truncate(
            draw,
            event["title"],
            event_font,
            available_width,
        )

        time_label = (
            f"{event['start'].strftime('%H:%M')}–"
            f"{event['end'].strftime('%H:%M')}"
        )

        if duration_minutes >= 45 and y2 - y1 >= 34:
            draw.text(
                (int(x1 + 8), y1 + 5),
                title,
                font=event_font,
                fill=INK,
            )
            draw.text(
                (int(x1 + 8), y1 + 24),
                time_label,
                font=event_time_font,
                fill=MUTED,
            )
        elif y2 - y1 >= 18:
            draw.text(
                (int(x1 + 6), y1 + 2),
                title,
                font=event_time_font,
                fill=INK,
            )

    # Current-time indicator
    if today:
        current_y = int(y_for(now))
        draw.line(
            (left - 5, current_y, right, current_y),
            fill=INK,
            width=3,
        )
        draw.ellipse(
            (left - 9, current_y - 4, left - 1, current_y + 4),
            fill=INK,
        )

        current_label = now.strftime("%H:%M")
        draw.rectangle(
            (margin - 3, current_y - 12, left - 12, current_y + 12),
            fill=WHITE,
        )
        draw.text(
            (margin, current_y - 10),
            current_label,
            font=hour_font,
            fill=INK,
        )

    # Footer
    draw.line(
        (margin, HEIGHT - 65, right, HEIGHT - 65),
        fill=LIGHT,
        width=2,
    )
    draw.text(
        (margin, HEIGHT - 52),
        "PERSONAL EVENTS  ·  WORK AVAILABILITY",
        font=small_font,
        fill=MUTED,
    )

    DAY_OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    image.save(DAY_OUTPUT, format="PNG", optimize=True)


def main():
    monday, start, end = week_bounds()
    token = get_access_token()

    personal = fetch_personal_events(token, start, end)
    work = fetch_work_busy(token, start, end) if WORK_CALENDAR else []

    agenda = build_agenda(personal, work, monday)
    render(agenda, monday)
    print(f"Rendered weekly image: {OUTPUT}")
    today = datetime.now(TIMEZONE).date()
    render_day(personal, work, today)
    print(f"Rendered daily image: {DAY_OUTPUT}")

    if os.getenv("CALENDAR_RENDER_ONLY") == "1":
        return

    publish()


if __name__ == "__main__":
    main()
