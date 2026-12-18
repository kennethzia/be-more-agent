"""Everyday helpers for Claudette (no Tk, no audio - agent.py does the talking and the screen):

  * Timers, reminders and alarms   "set a timer for 10 minutes", "remind me at 5 to feed the dog",
                                   "wake me up at 7", "how much time is left?", "cancel the timer"
  * Spelling and word meanings     "how do you spell giraffe?", "what does enormous mean?"
  * Voice volume words             "talk louder", "speak more quietly", "set your volume to 6"
  * Sleep words                    "go to sleep", "take a nap for 20 minutes", "wake up!"
  * Internet check                 online() - so she can say the internet is down instead of failing
  * Parent log                     every question of the day, summarised at night for the grown-ups
"""
import datetime
import json
import os
import re
import socket
import threading
import time

# ---------------------------------------------------------------------------------- numbers & times
_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
          "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "a": 1, "an": 1, "a couple of": 2,
          "couple of": 2, "a few": 3, "few": 3}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80,
         "ninety": 90}
NUMBER_RX = (r"\d+(?:\.\d+)?|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[- ](?:one|two|three|"
             r"four|five|six|seven|eight|nine))?|zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|"
             r"twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|an?|(?:a )?couple of|"
             r"(?:a )?few")


def word_number(w):
    """'25', 'twenty-five', 'an', 'a couple of' -> number, or None."""
    w = (w or "").strip().lower()
    try:
        return float(w)
    except ValueError:
        pass
    if w in _UNITS:
        return _UNITS[w]
    parts = re.split(r"[- ]", w)
    if parts and parts[0] in _TENS:
        return _TENS[parts[0]] + (_UNITS.get(parts[1], 0) if len(parts) > 1 else 0)
    return None


_UNIT_S = {"sec": 1, "second": 1, "min": 60, "minute": 60, "hour": 3600, "hr": 3600}
DURATION_RX = re.compile(rf"(?<!half )\b(?P<n>{NUMBER_RX})\s+(?P<u>seconds?|secs?|minutes?|mins?|hours?|hrs?)\b"
                         r"(?P<half>\s+and\s+a\s+half)?", re.I)
HALF_RX = re.compile(r"\bhalf (?:an? )?(?P<u>hour|minute)\b", re.I)


def parse_duration(text):
    """'10 minutes', 'an hour and a half', 'one hour 5 minutes', 'half an hour' -> seconds (or None)."""
    total, found = 0.0, False
    for m in DURATION_RX.finditer(text or ""):
        n = word_number(m.group("n"))
        if n is None:
            continue
        unit = _UNIT_S[re.sub(r"s$", "", m.group("u").lower())]
        total += n * unit + (unit / 2 if m.group("half") else 0)
        found = True
    for m in HALF_RX.finditer(text or ""):
        if not re.search(rf"\band a {m.group(0)}", text, re.I):
            total += _UNIT_S[m.group("u").lower()] / 2
            found = True
    return int(round(total)) if found and total > 0 else None


TIME_RX = re.compile(r"\b(?:at|for|by)\s+(?P<h>\d{1,2}|" + "|".join(sorted(
    [k for k in _UNITS if " " not in k and k not in ("a", "an", "few", "zero")], key=len, reverse=True)) + r")"
    r"(?:(?::|\s)(?P<m>\d{2}|o'?clock|thirty|fifteen|forty[- ]five|forty|fifty|twenty|ten|oh \w+))?"
    r"\s*(?P<ampm>a\.?\s?m\.?|p\.?\s?m\.?)?", re.I)
NOON_RX = re.compile(r"\b(?:at\s+)?(noon|midday|midnight)\b", re.I)


def parse_clock_time(text, now=None, prefer_am=False):
    """'at 5', 'at 5:30 pm', 'at seven thirty', 'at noon', 'tomorrow at 7 in the morning' -> the next
    datetime it means (or None). Without am/pm it picks whichever of 5 am / 5 pm comes next
    (prefer_am: 'wake me up at 7' means the morning, unless 'pm' / 'tonight' is said)."""
    now = now or datetime.datetime.now()
    if prefer_am and not re.search(r"\b(a\.?\s?m\.?|p\.?\s?m\.?|tonight|evening|afternoon|night|morning)\b",
                                   text or "", re.I):
        m = TIME_RX.search((text or "").lower())
        hour = word_number(m.group("h")) if m else None
        if hour is not None and hour < 12:
            text = f"{text} in the morning"
    t = (text or "").lower()
    m = NOON_RX.search(t)
    if m:
        hour, minute, ampm = (12 if m.group(1) != "midnight" else 0), 0, "fixed"
    else:
        m = TIME_RX.search(t)
        if not m:
            return None
        hour = word_number(m.group("h"))
        if hour is None or not 0 <= hour <= 23:
            return None
        hour = int(hour)
        mins = (m.group("m") or "").replace("o'clock", "").replace("oclock", "").strip()
        if mins.startswith("oh "):
            mins = mins[3:]
        minute = int(word_number(mins) or 0) if mins else 0
        if not 0 <= minute <= 59:
            return None
        ap = (m.group("ampm") or "").replace(".", "").replace(" ", "")
        if ap == "pm" or re.search(r"\b(tonight|this evening|in the (evening|afternoon)|at night)\b", t):
            ampm = "pm"
        elif ap == "am" or re.search(r"\bin the morning\b|\bthis morning\b", t):
            ampm = "am"
        else:
            ampm = "" if hour <= 12 else "fixed"
        if ampm == "pm" and hour < 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
    tomorrow = bool(re.search(r"\btomorrow\b", t))
    day = now.date() + datetime.timedelta(days=1 if tomorrow else 0)
    options = [hour] if ampm else sorted({hour % 12, hour % 12 + 12})
    for d in (day, day + datetime.timedelta(days=1)):
        for h in options:
            when = datetime.datetime.combine(d, datetime.time(h, minute))
            if when > now + datetime.timedelta(seconds=20):
                return when
    return None


def say_duration(seconds):
    """3725 -> '1 hour and 2 minutes'; 90 -> '1 minute and 30 seconds'."""
    s = int(round(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    parts = []
    if h:
        parts.append(f"{h} hour{'s' if h != 1 else ''}")
    if m:
        parts.append(f"{m} minute{'s' if m != 1 else ''}")
    if sec and h == 0 and (m < 10 or not m):
        parts.append(f"{sec} second{'s' if sec != 1 else ''}")
    if not parts:
        return "less than a second"
    return " and ".join(parts) if len(parts) <= 2 else f"{parts[0]}, {parts[1]} and {parts[2]}"


def duration_adj(seconds):
    """'a 10 minute timer' (not '10 minutes timer')."""
    return re.sub(r"\b(\d+) (second|minute|hour)s\b", r"\1 \2", say_duration(seconds))


def say_clock(when):
    h = when.hour % 12 or 12
    m = f":{when.minute:02d}" if when.minute else ""
    ampm = "AM" if when.hour < 12 else "PM"
    if when.hour == 12 and not when.minute:
        return "noon"
    return f"{h}{m} {ampm}"


def clock_display(seconds):
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


# ---------------------------------------------------------------------------------- timers
TIMER_RX = re.compile(r"\b(set|start|make|put on|begin)\b.{0,30}\b(timer|countdown|count down)\b|"
                      r"\btimer for\b|\b(timer|countdown) (of|on)\b|^\W*(\d+|\w+) (minutes?|seconds?|hours?) timer\b",
                      re.I)
ALARM_RX = re.compile(r"\b(set|make|put)\b.{0,20}\balarm\b|\balarm (for|at)\b|\bwake (me|us) up (at|by|in)\b", re.I)
REMIND_RX = re.compile(r"\bremind (me|us|him|her|them|sam|[a-z]+)\b|\bset (a|an) reminder\b", re.I)
LEFT_RX = re.compile(r"\bhow (much|long|many minutes)\b.{0,30}\b(left|remaining|to go)\b|"
                     r"\b(time|minutes?) left\b|\bhow'?s (the|my) timer\b|\bwhen (is|does) (the|my) (timer|alarm|reminder)\b|"
                     r"\bwhat (timers|alarms|reminders)\b|\b(any|my) (timers|alarms|reminders)\b", re.I)
CANCEL_RX = re.compile(r"\b(cancel|stop|delete|remove|turn off|clear|forget)\b.{0,20}\b(timers?|alarms?|reminders?)\b",
                       re.I)


def _you(text):
    """'feed my dog' -> 'feed your dog' (a reminder is read back to the person)."""
    swap = {"my": "your", "me": "you", "i": "you", "i'm": "you're", "myself": "yourself", "mine": "yours",
            "our": "your", "us": "you", "we": "you"}
    return re.sub(r"\b(my|me|i|i'm|myself|mine|our|us|we)\b", lambda m: swap[m.group(1).lower()], text, flags=re.I)


def reminder_task(text):
    """What to remind them about: 'remind me in 10 minutes to feed the dog' -> 'feed the dog'."""
    t = re.sub(r"^.*?\bremind (me|us|him|her|them|\w+)\b|^.*?\bset (a|an) reminder\b( for)?", "", text, count=1,
               flags=re.I)
    t = DURATION_RX.sub("", t)
    t = HALF_RX.sub("", t)
    t = TIME_RX.sub(" ", t)
    t = NOON_RX.sub(" ", t)
    t = re.sub(r"\b(in the (morning|evening|afternoon)|this (evening|afternoon|morning)|tomorrow|tonight|"
               r"please|claudette|o'?clock|and a half|from now|in|after)\b", " ", t, flags=re.I)
    t = re.sub(r"^\W*(to|that|about)\b", "", t.strip(), flags=re.I)
    t = re.sub(r"\s+", " ", t).strip(" .,!?")
    t = re.sub(r"\b(to|that|about|at|for)$", "", t, flags=re.I).strip(" .,!?")
    return _you(t)


class Timers:
    """Timers / reminders / alarms, saved in timers.json so a restart doesn't lose them.
    on_fire(entry) is called (from the timer thread) when one goes off."""

    def __init__(self, path="timers.json", on_fire=None):
        self.path = path
        self.on_fire = on_fire
        self.lock = threading.Lock()
        self.items = self._load()

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []

    def _save(self):
        try:
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(self.items, f, indent=1)
        except Exception as e:
            print(f"[TIMER] couldn't save: {e}", flush=True)

    def add(self, kind, due, label, message):
        with self.lock:
            entry = {"id": int(time.time() * 1000), "kind": kind, "due": float(due), "label": label,
                     "message": message}
            self.items.append(entry)
            self.items.sort(key=lambda e: e["due"])
            self._save()
        print(f"[TIMER] {kind} set: {label} -> {datetime.datetime.fromtimestamp(due):%H:%M:%S}", flush=True)
        return entry

    def cancel(self, kind=None):
        with self.lock:
            gone = [e for e in self.items if kind is None or e["kind"] == kind]
            self.items = [e for e in self.items if e not in gone]
            self._save()
        return gone

    def pending(self, kind=None):
        with self.lock:
            return [dict(e) for e in self.items if kind is None or e["kind"] == kind]

    def badge(self):
        """Text for the little on-screen countdown: the soonest timer, e.g. 'Timer 4:32'."""
        timers = self.pending("timer")
        if not timers:
            return ""
        left = timers[0]["due"] - time.time()
        more = f"  +{len(timers) - 1}" if len(timers) > 1 else ""
        return f"Timer {clock_display(left)}{more}"

    def start(self):
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        while True:
            now = time.time()
            due = []
            with self.lock:
                for e in list(self.items):
                    if e["due"] <= now:
                        self.items.remove(e)
                        due.append(e)
                if due:
                    self._save()
            for e in due:
                late = now - e["due"]
                if late > 30 * 60:                 # (she was switched off when it was due)
                    print(f"[TIMER] missed while off: {e['label']}", flush=True)
                    continue
                print(f"[TIMER] {e['kind']} done: {e['label']}", flush=True)
                if self.on_fire:
                    try:
                        self.on_fire(e)
                    except Exception as ex:
                        print(f"[TIMER] on_fire failed: {ex}", flush=True)
            time.sleep(0.5)


# ---------------------------------------------------------------------------------- words
SPELL_RX = re.compile(r"\bhow (?:do|would|should|can|did) (?:you|i|we|u) spell\s+(?P<a>.+)|"
                      r"\bhow (?:is|do you) (?P<b>.+?) (?:spelled|spelt)\b|"
                      r"\bwhat'?s the spelling (?:of|for)\s+(?P<c>.+)|"
                      r"^\W*(?:(?:hey|hi|ok|okay)\W+)?(?:claudette\W+)?(?:can you |could you |please )?"
                      r"spell(?: out)?\s+(?P<d>.+)", re.I)
DEFINE_RX = re.compile(r"\bwhat (?:does|do|did) (?:the word )?(?P<a>[\w' -]{2,40}?) mean\b|"
                       r"\bwhat(?: is|'s) the meaning of (?:the word )?(?P<b>[\w' -]{2,40})|"
                       r"\bmeaning of the word (?P<c>[\w' -]{2,40})|"
                       r"^\W*(?:(?:hey|hi|ok|okay)\W+)?(?:claudette\W+)?(?:can you |please )?define (?:the word )?"
                       r"(?P<d>[\w' -]{2,40})|\bwhat(?: is|'s) (?:a|an) (?P<e>[\w'-]{3,25}) mean\b", re.I)
NOT_A_WORD = re.compile(r"^(that|this|it|these|those|you|your name|my name|that word|this word|they|he|she)$", re.I)


def _clean_word(w):
    w = re.sub(r"\b(the word|for me|please|claudette|again|out loud)\b", " ", w or "", flags=re.I)
    w = re.sub(r"[^\w' -]", " ", w)
    w = re.sub(r"\s+", " ", w).strip(" '-")
    return w


def spell_request(text):
    """'How do you spell giraffe?' -> 'giraffe' (or None)."""
    m = SPELL_RX.search(text or "")
    if not m:
        return None
    w = _clean_word(next(g for g in m.groups() if g))
    if not w or len(w.split()) > 3 or NOT_A_WORD.match(w):
        return None
    return w


def define_request(text):
    """'What does enormous mean?' -> 'enormous' (or None). 'What does that mean?' is left to the chat."""
    m = DEFINE_RX.search(text or "")
    if not m:
        return None
    w = _clean_word(next(g for g in m.groups() if g))
    if not w or len(w.split()) > 3 or NOT_A_WORD.match(w):
        return None
    return w


def spelled_out(word):
    """'ice cream' -> 'I, C, E, space, C, R, E, A, M' (for speaking)."""
    out = []
    for ch in word.upper():
        if ch == " ":
            out.append("space")
        elif ch == "'":
            out.append("apostrophe")
        elif ch == "-":
            out.append("dash")
        elif ch.isalnum():
            out.append(ch)
    return ", ".join(out)


# ---------------------------------------------------------------------------------- volume & sleep
LOUDER_RX = re.compile(r"\b(talk|speak|be|sound) (a bit |a little |much )?(louder|up)\b|\bspeak up\b|"
                       r"\bi can'?t hear you\b|\b(turn|bring) (your voice|yourself|you) up\b|"
                       r"\b(your|the) volume up\b|\bvolume up\b|^\W*louder\W*(please\W*)?$|"
                       r"\b(you'?re|you are) too quiet\b", re.I)
QUIETER_RX = re.compile(r"\b(talk|speak|be|sound) (a bit |a little |much )?(quieter|softer|more quietly|"
                        r"more softly|quietly|softly|lower)\b|\b(turn|bring) (your voice|yourself|you) down\b|"
                        r"\b(your|the) volume down\b|\bvolume down\b|^\W*(quieter|softer)\W*(please\W*)?$|"
                        r"\b(you'?re|you are) (too|so) loud\b|\bnot so loud\b|\b(use your|inside) (inside|quiet) voice\b",
                        re.I)
SET_VOLUME_RX = re.compile(rf"\b(?:volume|voice)\b.{{0,15}}\b(?:to|at|on|is)\s+(?P<n>{NUMBER_RX}|max(?:imum)?|"
                           r"full|min(?:imum)?|low(?:est)?|high(?:est)?|half)\b", re.I)
VOLUME_ASK_RX = re.compile(r"\bwhat'?s? (is )?your volume\b|\bhow loud are you\b", re.I)

SLEEP_RX = re.compile(r"\b(go|going|time) (to|for) (sleep|bed|beddy|night[- ]night)\b|\btake a nap\b|\bnap time\b|"
                      r"\bsleep mode\b|\bgo (to )?night[- ]night\b|\bhave a (nap|rest|sleep)\b|"
                      r"\b(go|be) quiet for (a while|now|the night)\b|\bstop listening for (a while|now|the night)\b|"
                      r"\bsleep (for|until|till)\b", re.I)
GOODNIGHT_RX = re.compile(r"^\W*(?:(?:ok|okay|alright)\W+)?(good ?night|nighty?[- ]night|sweet dreams)\W*"
                          r"(?:claudette)?\W*$", re.I)
WAKE_UP_RX = re.compile(r"\bwake[- ]?up\b|\bgood morning\b|\bare you (awake|up)\b|^\W*(get up|rise and shine)\W*$|"
                        r"\bstop sleeping\b|\bwake\b", re.I)
BEDTIME_STORY_RX = re.compile(r"\b(bed ?time|sleepy|sleep|good ?night|night ?time|calm|quiet|cozy) stor(y|ies)\b|"
                              r"\bstor(y|ies) (before|for|at) (bed|sleep|night)\b|\bstory to (help me )?(fall asleep|sleep)\b",
                              re.I)
PARENT_REPORT_RX = re.compile(r"\b(parent|parents'?|grown[- ]?up|daily) (report|summary|notes?)\b", re.I)


# ---------------------------------------------------------------------------------- internet
_online = {"t": 0.0, "ok": True}


def online(max_age=30):
    """Quick 'is the internet there?' check (cached for max_age seconds; ~1 s when it's down)."""
    if time.time() - _online["t"] < max_age:
        return _online["ok"]
    ok = False
    for host in (("1.1.1.1", 53), ("8.8.8.8", 53)):
        try:
            socket.create_connection(host, timeout=1.5).close()
            ok = True
            break
        except OSError:
            continue
    if ok != _online["ok"]:
        print(f"[NET] Internet {'is back' if ok else 'is down'}", flush=True)
    _online.update(t=time.time(), ok=ok)
    return ok


# ---------------------------------------------------------------------------------- parent log
class ParentLog:
    """Everything the kids asked each day (parent_log/2026-12-15.jsonl), and a short summary written at
    night (parent_reports/2026-12-15.txt): how often she was used, what about, and any safety alerts.
    Everything stays on the robot."""

    def __init__(self, log_dir="parent_log", report_dir="parent_reports", alert_log="parent_alerts.log"):
        self.log_dir, self.report_dir, self.alert_log = log_dir, report_dir, alert_log
        self.lock = threading.Lock()

    def add(self, who, said, reply, how="voice"):
        now = datetime.datetime.now()
        entry = {"time": now.strftime("%H:%M:%S"), "who": who, "said": (said or "")[:300],
                 "reply": re.sub(r"\s+", " ", reply or "")[:300], "how": how}
        try:
            os.makedirs(self.log_dir, exist_ok=True)
            with self.lock, open(os.path.join(self.log_dir, f"{now:%Y-%m-%d}.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(entry) + "\n")
        except Exception as e:
            print(f"[PARENT] couldn't log: {e}", flush=True)

    def entries(self, day):
        try:
            with open(os.path.join(self.log_dir, f"{day}.jsonl"), encoding="utf-8") as f:
                return [json.loads(line) for line in f if line.strip()]
        except Exception:
            return []

    def alerts(self, day):
        out = []
        try:
            with open(self.alert_log, encoding="utf-8") as f:
                for line in f:
                    try:
                        a = json.loads(line)
                    except Exception:
                        continue
                    if str(a.get("time", "")).startswith(day):
                        out.append(a)
        except Exception:
            pass
        return out

    def summarise(self, day, llm=None):
        """Writes parent_reports/<day>.txt and returns its text (or None if nothing happened that day)."""
        entries = [e for e in self.entries(day) if e.get("said")]
        alerts = self.alerts(day)
        if not entries and not alerts:
            return None
        nice_day = datetime.date.fromisoformat(day).strftime("%A, %B %d").replace(" 0", " ")
        lines = [f"Claudette's day - {nice_day}", ""]
        if entries:
            first, last = entries[0]["time"][:5], entries[-1]["time"][:5]
            lines.append(f"Talked {len(entries)} time{'s' if len(entries) != 1 else ''}, between {first} and {last}.")
            topics = ""
            if llm:
                said = "\n".join(f"- {e['said']}" for e in entries[-120:])
                try:
                    topics = llm([
                        {"role": "system", "content": (
                            "You write a short note for parents about what their children asked a home robot "
                            "today. Use 3 to 6 short bullet points starting with '- ', grouped by topic (games "
                            "played, things they were curious about, music, photos...). Be factual and warm. "
                            "Ignore background noise and half sentences. No introduction, just the bullets.")},
                        {"role": "user", "content": f"What the children said today:\n{said}"}]).strip()
                except Exception as e:
                    print(f"[PARENT] summary failed: {e}", flush=True)
            if topics:
                lines += ["", "What they did:", topics]
            lines += ["", "Some of what was said:"]
            lines += [f"  {e['time'][:5]}  {e['said']}" for e in entries[-15:]]
        if alerts:
            lines += ["", f"Safety alerts ({len(alerts)}):"]
            lines += [f"  {a.get('time', '')[11:16]}  [{a.get('category')}] {a.get('child_said', '')[:160]}"
                      for a in alerts]
        else:
            lines += ["", "No safety alerts today."]
        text = "\n".join(lines) + "\n"
        try:
            os.makedirs(self.report_dir, exist_ok=True)
            with open(os.path.join(self.report_dir, f"{day}.txt"), "w", encoding="utf-8") as f:
                f.write(text)
        except Exception as e:
            print(f"[PARENT] couldn't write the report: {e}", flush=True)
        return text

    def latest_report(self):
        try:
            files = sorted(f for f in os.listdir(self.report_dir) if f.endswith(".txt"))
        except Exception:
            return None, None
        if not files:
            return None, None
        with open(os.path.join(self.report_dir, files[-1]), encoding="utf-8") as f:
            return files[-1][:-4], f.read()

    def tidy(self, keep_days=60):
        cutoff = (datetime.date.today() - datetime.timedelta(days=keep_days)).isoformat()
        removed = 0
        for d in (self.log_dir, self.report_dir):
            try:
                for f in os.listdir(d):
                    if f[:10] < cutoff:
                        os.remove(os.path.join(d, f))
                        removed += 1
            except Exception:
                pass
        return removed
