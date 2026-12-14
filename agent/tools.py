import os, json, requests
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

DATABASE = os.getenv("DATA_BASE_URL")
CALENDAR_FILE = Path(__file__).resolve().parent.parent / "var" / "calendar.jsonl"

NO_DATA = ("No data for this place and date (HTTP 404). Only retry if the city was not a key from the index "
           "(e.g. munich instead of muenchen). Otherwise this is final: do not look for this data elsewhere, "
           "tell the user that there is no data.")
NO_PATH = ("No data at this path (HTTP 404). Only paths from the endpoints in the index exist. "
           "If the path was built from an endpoint, this is final: do not try variations, "
           "tell the user that there is no data.")
NO_NOTE = ("No note with this id (HTTP 404). Only ids from list_notes exist. "
           "If the id was taken from list_notes, this is final: tell the user that there is no such note.")


def http_error(r, not_found):
    return not_found if r.status_code == 404 else f"Error: HTTP {r.status_code}"


def read_data(path=""):
    url = f"{DATABASE}/{path.lstrip('/')}" if path else DATABASE
    r = requests.get(url, timeout=10)
    if not r.ok:
        return False, http_error(r, NO_PATH)
    return True, r.text[:20000]


def get_weather(city, date):
    r = requests.get(f"{DATABASE}/weather/{city}/{date}.json", timeout=10)
    if not r.ok:
        return False, http_error(r, NO_DATA)
    return True, r.text[:20000]


def get_train_connections(destination, date, origin=None):
    if not origin:                              # no start given --> home city of the user
        r = requests.get(f"{DATABASE}/context.json", timeout=10)
        if not r.ok:
            return False, f"Error: HTTP {r.status_code}"
        origin = r.json()["home"].lower()
    r = requests.get(f"{DATABASE}/transit/{origin}/{destination}/{date}.json", timeout=10)
    if not r.ok:
        return False, http_error(r, NO_DATA)
    return True, r.text[:20000]


def list_notes():
    r = requests.get(f"{DATABASE}/notes/index.json", timeout=10)
    if not r.ok:
        return False, http_error(r, NO_PATH)
    return True, r.text[:20000]


def read_note(note_id):
    r = requests.get(f"{DATABASE}/notes/{note_id}.md", timeout=10)
    if not r.ok:
        return False, http_error(r, NO_NOTE)
    return True, r.text[:20000]


def create_event(date, start, end, title, location=""):
    event = {
        "date": date,
        "start": start,
        "end": end,
        "all_day": False,
        "title": title,
        "location": location,
    }
    CALENDAR_FILE.parent.mkdir(exist_ok=True)              # create var/ if missing
    with open(CALENDAR_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(event, ensure_ascii=False) + "\n")
    return True, f"Appointment created: {json.dumps(event, ensure_ascii=False)}"


# defines which tools are irreversible --> only these need approval
IRREVERSIBLE = {"create_event"}

functions = {
    "read_data": read_data,
    "get_weather": get_weather,
    "get_train_connections": get_train_connections,
    "list_notes": list_notes,
    "read_note": read_note,
    "create_event": create_event,
}

tools = [{
    "type": "function",
    "function": {
        "name": "read_data",
        "description": "Reads data from the API. Call with an empty path first to get the index of available paths.",
        "parameters": {
            "type": "object",
            "properties": {"path": {"type": "string"}},
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "get_weather",
        "description": "Returns the weather of a city on a day. City in lowercase German name without umlauts (e.g. muenchen, not munich), date as YYYY-MM-DD.",
        "parameters": {
            "type": "object",
            "properties": {"city": {"type": "string"}, "date": {"type": "string"}},
            "required": ["city", "date"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "get_train_connections",
        "description": "Returns the train connections between two cities on a day. Leave out origin if the user names no start, then their home city is used. Cities in lowercase German names without umlauts (e.g. muenchen, not munich), date as YYYY-MM-DD.",
        "parameters": {
            "type": "object",
            "properties": {"origin": {"type": "string"}, "destination": {"type": "string"}, "date": {"type": "string"}},
            "required": ["destination", "date"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "list_notes",
        "description": "Returns the list of the user's notes with id, date and title. Call this first to find the id of a note.",
        "parameters": {"type": "object", "properties": {}},
    },
}, {
    "type": "function",
    "function": {
        "name": "read_note",
        "description": "Returns one note in full as Markdown. note_id must be an id from list_notes.",
        "parameters": {
            "type": "object",
            "properties": {"note_id": {"type": "string"}},
            "required": ["note_id"],
        },
    },
}, {
    "type": "function",
    "function": {
        "name": "create_event",
        "description": "Creates an appointment in the user's calendar. Date as YYYY-MM-DD, start and end as HH:MM (24h).",
        "parameters": {
            "type": "object",
            "properties": {
                "date": {"type": "string"},
                "start": {"type": "string"},
                "end": {"type": "string"},
                "title": {"type": "string"},
                "location": {"type": "string"},
            },
            "required": ["date", "start", "end", "title"],
        },
    },
}]