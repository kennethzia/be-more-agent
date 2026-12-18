"""Family calendar for Be More Agent - read-only.

Reads one or more calendars from their secret iCal (.ics) address. For Google Calendar:
  calendar.google.com -> Settings (gear) -> click the family calendar on the left ->
  "Integrate calendar" -> copy "Secret address in iCal format" (ends in /basic.ics)
and put it in config.json:  "calendar_urls": ["https://calendar.google.com/calendar/ical/.../basic.ics"]
(or {"url": "...", "name": "Soccer"} to give a calendar a name).

Claudette can only READ the calendar - she can't add, change or delete events. Treat the secret
address like a password: anyone who has it can see the calendar.
Events whose title contains a word from "calendar_hide_words" (default: "private") are never read out.
Events matching "calendar_relabel" are shown and read with a plain label instead of their title,
e.g. "Kayefield dental cleaning" -> "Medical appointment" (the time still shows).
"""

# Used when config.json has no "calendar_relabel"
DEFAULT_RELABEL = {
    "Medical appointment": ["doctor", "dr", "dentist", "dental", "orthodontist", "optometrist", "eye exam", "eye check", "eye doctor",
                            "pediatrician", "physician", "checkup", "check-up", "physical", "clinic",
                            "hospital", "therapy", "therapist", "vaccine", "flu shot", "medical", "urgent care"],
}
import datetime
import re
import threading
import time
import urllib.request

try:
    import icalendar
    import recurring_ical_events
except ImportError:                      # pip install icalendar recurring-ical-events
    icalendar = recurring_ical_events = None


class FamilyCalendar:
    def __init__(self, urls=None, refresh_minutes=15, hide_words=("private",), relabel=None):
        rules = DEFAULT_RELABEL if relabel is None else relabel
        self.relabel = [(label, re.compile(r"\b(" + "|".join(re.escape(w.lower()) for w in words) + r")\b", re.I))
                        for label, words in (rules or {}).items() if words]
        self.sources = []
        for u in urls or []:
            if isinstance(u, str) and u.strip():
                self.sources.append({"url": u.strip(), "name": None})
            elif isinstance(u, dict) and u.get("url"):
                self.sources.append({"url": u["url"].strip(), "name": u.get("name")})
        self.refresh_s = max(60, float(refresh_minutes or 15) * 60)
        self.hide_words = [w.lower() for w in (hide_words or []) if w]
        self._cals = {}                   # url -> (name, icalendar.Calendar)
        self._fetched_at = 0.0
        self._lock = threading.Lock()
        if self.enabled:
            threading.Thread(target=self._keep_fresh, daemon=True).start()

    @property
    def enabled(self):
        return bool(self.sources) and icalendar is not None

    # ------------------------------------------------------------------ download
    def _download(self):
        got = 0
        for src in self.sources:
            try:
                req = urllib.request.Request(src["url"], headers={"User-Agent": "be-more-agent/1.0"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    cal = icalendar.Calendar.from_ical(r.read())
                name = src["name"] or str(cal.get("X-WR-CALNAME", "") or "") or "calendar"
                with self._lock:
                    self._cals[src["url"]] = (name, cal)
                got += 1
            except Exception as e:            # keep the last good copy
                print(f"[CALENDAR] Could not read a calendar: {str(e)[:80]}", flush=True)
        if got:
            self._fetched_at = time.time()
            print(f"[CALENDAR] Updated {got} calendar(s)", flush=True)
        return got

    def _keep_fresh(self):
        while True:
            self._download()
            time.sleep(self.refresh_s)

    def ready(self, wait=8):
        """True once at least one calendar has been read (waits a little on the first question)."""
        end = time.time() + wait
        while not self._cals and time.time() < end:
            time.sleep(0.2)
        if not self._cals:
            self._download()
        return bool(self._cals)

    # ------------------------------------------------------------------ events
    @staticmethod
    def _local(value):
        """icalendar date/datetime -> (local naive datetime, all_day)."""
        if isinstance(value, datetime.datetime):
            if value.tzinfo is not None:
                value = value.astimezone().replace(tzinfo=None)
            return value, False
        return datetime.datetime.combine(value, datetime.time()), True

    def events(self, start, end):
        """Events overlapping [start, end) (local naive datetimes), sorted:
        [{'title', 'start', 'end', 'all_day', 'where', 'calendar'}]."""
        tz = datetime.datetime.now().astimezone().tzinfo
        a, b = start.replace(tzinfo=tz), end.replace(tzinfo=tz)
        out, seen = [], set()
        with self._lock:
            cals = list(self._cals.values())
        for name, cal in cals:
            try:
                found = recurring_ical_events.of(cal).between(a, b)
            except Exception as e:
                print(f"[CALENDAR] Could not read events: {e}", flush=True)
                continue
            for ev in found:
                title = str(ev.get("SUMMARY", "") or "").strip()
                if not title or any(w in title.lower() for w in self.hide_words):
                    continue
                if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                    continue
                s, all_day = self._local(ev.decoded("DTSTART"))
                e = self._local(ev.decoded("DTEND"))[0] if ev.get("DTEND") else \
                    s + (datetime.timedelta(days=1) if all_day else datetime.timedelta(hours=1))
                key = (title.lower(), s)
                if key in seen:               # the same event on two shared calendars
                    continue
                seen.add(key)
                original = title
                for label, rx in self.relabel:
                    if rx.search(title):
                        title = label             # "Kayefield dental cleaning" -> "Medical appointment"
                        break
                out.append({"title": title, "original": original, "start": s, "end": e, "all_day": all_day,
                            "where": str(ev.get("LOCATION", "") or "").split(",")[0].strip(),
                            "calendar": name})
        out.sort(key=lambda x: (x["start"], not x["all_day"]))
        return out
