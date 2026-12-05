from dotenv import dotenv_values, set_key
from google_auth_oauthlib.flow import InstalledAppFlow

env = dotenv_values(".env")

client_id = env["GCLOUD_PERSONAL_APP_CLIENT_ID"]
client_secret = env["GCLOUD_PERSONAL_APP_CLIENT_SECRET"]

config = {
    "installed": {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": ["http://localhost"],
    }
}

flow = InstalledAppFlow.from_client_config(
    config,
    scopes=["https://www.googleapis.com/auth/calendar.readonly"],
)

credentials = flow.run_local_server(
    host="localhost",
    port=0,
    access_type="offline",
    prompt="consent",
)

if not credentials.refresh_token:
    raise SystemExit("No refresh token returned.")

set_key(".env", "GOOGLE_CALENDAR_REFRESH_TOKEN", credentials.refresh_token)
print("Saved local Google Calendar refresh token to .env")