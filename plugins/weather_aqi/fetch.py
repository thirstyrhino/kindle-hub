"""Weather and air quality for Delhi, Hyderabad and Chennai."""

from datetime import datetime

from core import fmt

FORECAST = "https://api.open-meteo.com/v1/forecast"
AIR = "https://air-quality-api.open-meteo.com/v1/air-quality"

CITIES = [
    ("Delhi", 28.6139, 77.2090),
    ("Hyderabad", 17.3850, 78.4867),
    ("Chennai", 13.0827, 80.2707),
]


def fetch(ctx):
    tz = ctx.cfg.get("timezone", "Asia/Kolkata")
    cities = []

    for name, latitude, longitude in CITIES:
        params = {
            "latitude": latitude,
            "longitude": longitude,
            "timezone": tz,
            "forecast_days": 2,
            "current": (
                "temperature_2m,apparent_temperature,"
                "relative_humidity_2m,weather_code,"
                "wind_speed_10m,is_day"
            ),
            "hourly": (
                "temperature_2m,precipitation_probability,"
                "weather_code,is_day"
            ),
            "daily": (
                "weather_code,temperature_2m_max,"
                "temperature_2m_min,precipitation_probability_max"
            ),
        }

        fc = ctx.get_json(FORECAST, params=params)
        cur = fc["current"]
        hourly = fc["hourly"]
        daily = fc["daily"]

        label, icon = fmt.weather(
            cur.get("weather_code"),
            cur.get("is_day", 1) != 0,
        )

        # Find the first hourly forecast at or after the current hour.
        current_time = cur["time"]
        start = next(
            (i for i, t in enumerate(hourly["time"]) if t >= current_time),
            0,
        )

        # Eight points at three-hour intervals: approximately the next 24 hours.
        points = []
        for i in range(8):
            index = start + i * 3
            if index >= len(hourly["time"]):
                break

            time = datetime.fromisoformat(hourly["time"][index])
            hour_label = time.strftime("%I %p").lstrip("0")
            point_label, point_icon = fmt.weather(
                hourly["weather_code"][index],
                hourly["is_day"][index] != 0,
            )

            points.append({
                "label": hour_label,
                "temp": round(hourly["temperature_2m"][index]),
                "rain": hourly["precipitation_probability"][index],
                "icon": point_icon,
            })

        graph_svg = fmt.hourly_chart(
            points,
            width=430,
            height=190,
        )

        # AQI is independent of the forecast request; retain weather if it fails.
        try:
            aq = ctx.get_json(AIR, params={
                "latitude": latitude,
                "longitude": longitude,
                "timezone": tz,
                "current": "us_aqi,pm2_5",
            })
            aq_cur = aq.get("current", {})
        except Exception as e:
            ctx.log(f"{name} air quality unavailable: {e}")
            aq_cur = {}

        aqi = aq_cur.get("us_aqi")
        band = fmt.aqi_band(aqi)
        pm25 = aq_cur.get("pm2_5")

        # Tomorrow is the second daily entry.
        tomorrow_label, tomorrow_icon = fmt.weather(daily["weather_code"][1])
        tomorrow_rain = daily["precipitation_probability_max"][1]

        cities.append({
            "name": name,
            "temp": round(cur["temperature_2m"]),
            "feels": round(cur["apparent_temperature"]),
            "humidity": round(cur["relative_humidity_2m"]),
            "wind": round(cur["wind_speed_10m"]),
            "label": label,
            "icon_svg": fmt.icon_svg(icon, 100),

            "aqi_value": band["value"] if band["value"] is not None else "—",
            "aqi_label": band["label"],
            "pm25_display": f"{round(pm25)} µg/m³" if pm25 is not None else "PM2.5 unavailable",

            "tomorrow_high": round(daily["temperature_2m_max"][1]),
            "tomorrow_low": round(daily["temperature_2m_min"][1]),
            "tomorrow_label": tomorrow_label,
            "tomorrow_icon_svg": fmt.icon_svg(tomorrow_icon, 42),
            "tomorrow_rain_display": (
                f"Rain {round(tomorrow_rain)}%"
                if tomorrow_rain is not None else "Rain —"
            ),

            "graph_svg": graph_svg,
        })

    return {
        "available": True,
        "location": "India",
        "cities": cities,
    }


def tile(data):
    """Summary for the Kindle Hub card on Bookshelf's home screen."""
    cities = data["cities"]
    hyderabad = cities[1]

    return {
        "heading": "Weather",
        "value": f"{hyderabad['temp']}°",
        "suffix": f"Hyderabad · {hyderabad['label']}",
        "sub": f"Delhi {cities[0]['temp']}° · Chennai {cities[2]['temp']}°",
        "context": (
            f"AQI {hyderabad['aqi_value']} · "
            f"{hyderabad['aqi_label']}"
        ),
    }
