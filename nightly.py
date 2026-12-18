"""Claudette's night-time chores (by default 11 pm - 6 am, once a night, only when nobody has used
her for a while). Each step is logged with [NIGHTLY]; if someone wakes her up mid-way she stops
and finishes later in the night.

  1. photos:   thumbnails for the gallery, and a copy of each new photo with her face in it
  2. memory:   condense what she's learned about each person (merge repeats, drop mix-ups)
  3. report:   the parents' daily report (parent_reports/<day>.txt) - what the kids asked about
  4. tidy:     trim big log files, delete old backup files, report free disk space
  4. updates:  re-download her chat model if a newer build of the same model is out
  5. restart:  a fresh start (frees GPU memory that the speech-to-text needs) - Jetson only

config.json:
  "nightly": true, "nightly_start": 23, "nightly_end": 6, "nightly_quiet_minutes": 20,
  "nightly_model_update": true, "nightly_restart": false (the Jetson override turns it on)
"""
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time

STATE_FILE = "nightly_state.json"
LOG_LIMIT = 2_000_000
BACKUP_DAYS = 30


def log(msg):
    print(f"[NIGHTLY] {msg}", flush=True)


class Interrupted(Exception):
    """Someone started talking to her: stop for now, try again later tonight."""


class NightlyCare:
    def __init__(self, config, is_quiet, photo_files, photo_dir, memory, llm, text_model,
                 faces_dir="faces", restart=None, status=None, summary=None):
        self.summary = summary              # (day) -> the parents' report text for that day, or None
        self.cfg = config or {}
        self.is_quiet = is_quiet            # () -> True when she's idle and nobody's used her for a while
        self.photo_files = photo_files      # () -> paths of the gallery's photos
        self.photo_dir = photo_dir
        self.memory = memory                # FamilyMemory
        self.llm = llm                      # (messages) -> reply text
        self.text_model = text_model
        self.faces_dir = faces_dir
        self.restart = restart              # () -> restarts the robot (doesn't return)
        self.status = status or (lambda msg: None)
        self.start_h = int(self.cfg.get("nightly_start", 23))
        self.end_h = int(self.cfg.get("nightly_end", 6))

    # ------------------------------------------------------------------ scheduling
    def start(self):
        if not self.cfg.get("nightly", True):
            log("off (\"nightly\": false)")
            return
        log(f"chores scheduled between {self.start_h}:00 and {self.end_h}:00")
        threading.Thread(target=self._loop, daemon=True).start()

    def in_window(self, now=None):
        h = (now or datetime.datetime.now()).hour
        if self.start_h > self.end_h:                        # e.g. 23 -> 6 crosses midnight
            return h >= self.start_h or h < self.end_h
        return self.start_h <= h < self.end_h

    @staticmethod
    def night_of(now=None):
        """The evening a night belongs to: 2 am on the 6th is the night of the 5th."""
        now = now or datetime.datetime.now()
        return (now - datetime.timedelta(hours=12)).date().isoformat()

    def _state(self):
        try:
            with open(STATE_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}

    def _save_state(self, **kw):
        s = self._state()
        s.update(kw)
        try:
            with open(STATE_FILE, "w", encoding="utf-8") as f:
                json.dump(s, f, indent=1)
        except Exception as e:
            log(f"couldn't save {STATE_FILE}: {e}")

    def _loop(self):
        time.sleep(60)
        while True:
            try:
                if self.in_window() and self._state().get("done_night") != self.night_of() and self.is_quiet():
                    self.run()
            except Exception as e:
                log(f"error: {e}")
            time.sleep(120)

    def _check(self):
        if not self.is_quiet():
            raise Interrupted()

    # ------------------------------------------------------------------ the chores
    def run(self, force=False):
        """All the chores. force=True runs them now (for testing) and never restarts."""
        log("starting the night-time chores")
        self.status("Tidying up for the night...")
        t0 = time.time()
        report = {}
        try:
            for name, step in (("photos", self.do_photos), ("memory", self.do_memory),
                               ("report", self.do_report), ("tidy", self.do_tidy), ("updates", self.do_updates)):
                if not force:
                    self._check()
                try:
                    report[name] = step(force)
                except Interrupted:
                    raise
                except Exception as e:
                    report[name] = f"failed: {e}"
                    log(f"{name} failed: {e}")
        except Interrupted:
            log("someone woke me up - I'll finish later tonight")
            self.status("")
            return report
        self._save_state(done_night=self.night_of(), finished=datetime.datetime.now().isoformat(timespec="seconds"),
                         report=report)
        log(f"all done in {time.time() - t0:.0f}s: {report}")
        self.status("")
        if not force and self.cfg.get("nightly_restart") and self.restart:
            log("restarting for a fresh start")
            time.sleep(2)
            self.restart()
        return report

    def do_photos(self, force=False):
        """Gallery thumbnails, and a copy of each photo with Claudette peeking in."""
        import photo_fun
        made_fun = made_thumbs = 0
        fun_dir = os.path.join(self.photo_dir, "fun")
        thumb_dir = os.path.join(self.photo_dir, "thumbs")
        for path in self.photo_files():
            if not force:
                self._check()
            base = os.path.basename(path)
            fun = os.path.join(fun_dir, base)
            try:
                if not os.path.exists(fun):
                    photo_fun.add_claudette(path, fun, self.faces_dir)
                    made_fun += 1
                for src, dst in ((path, os.path.join(thumb_dir, base)), (fun, os.path.join(thumb_dir, "fun-" + base))):
                    if os.path.exists(src) and not os.path.exists(dst):
                        photo_fun.make_thumb(src, dst)
                        made_thumbs += 1
            except Exception as e:
                log(f"photo {base}: {e}")
        log(f"photos: put my face in {made_fun}, made {made_thumbs} thumbnails")
        return {"fun": made_fun, "thumbs": made_thumbs}

    def do_memory(self, force=False):
        """Condense each person's remembered facts (and the family's) with the chat model."""
        changed = {}
        if os.path.exists(self.memory.path):
            shutil.copy2(self.memory.path, self.memory.path + ".before-night")
        for who in [None] + self.memory.people():
            if not force:
                self._check()
            before = len(self.memory.facts(who) if who else self.memory.data["family"]["facts"])
            after = self.memory.condense(who, self.llm)
            if after is not None and after != before:
                changed[who or "family"] = f"{before}->{after}"
        log(f"memory: {changed or 'nothing to condense'}")
        return changed

    def do_report(self, force=False):
        """The parents' daily report (parent_reports/<day>.txt): what the kids asked about today."""
        if not self.summary:
            return "skipped"
        day = self.night_of()
        text = self.summary(day)
        log(f"report: {'written for ' + day if text else 'nothing happened today'}")
        return "written" if text else "nothing today"

    def do_tidy(self, force=False):
        trimmed = []
        for path in ("robot.log", "robot_hang.log", "audio_watch.log"):
            try:
                if os.path.exists(path) and os.path.getsize(path) > LOG_LIMIT:
                    shutil.copy2(path, path + ".1")
                    os.truncate(path, 0)            # the robot keeps writing (append mode) at the new end
                    trimmed.append(path)
            except Exception as e:
                log(f"couldn't trim {path}: {e}")
        # backup files we made (profiles.backup-..., family_memory.backup-...): keep a month,
        # and always the newest two of each kind
        removed = []
        cutoff = time.time() - BACKUP_DAYS * 86400
        groups = {}
        for f in glob.glob("*.backup*.json"):
            groups.setdefault(f.split(".backup")[0], []).append(f)
        for files in groups.values():
            files.sort(key=os.path.getmtime, reverse=True)
            for f in files[2:]:
                if os.path.getmtime(f) < cutoff:
                    try:
                        os.remove(f)
                        removed.append(f)
                    except Exception:
                        pass
        free = shutil.disk_usage(".").free / 1e9
        log(f"tidy: trimmed {trimmed or 'no logs'}, removed {len(removed)} old backups, {free:.0f} GB free")
        return {"logs": trimmed, "backups_removed": removed, "free_gb": round(free, 1)}

    def do_updates(self, force=False):
        """`ollama pull` the chat model: only downloads if a newer build of the same model is out."""
        if not self.cfg.get("nightly_model_update", True) or not shutil.which("ollama"):
            return "skipped"

        def model_id():
            try:
                out = subprocess.run(["ollama", "list"], capture_output=True, text=True, timeout=30).stdout
                for line in out.splitlines():
                    parts = line.split()
                    if parts and parts[0] == self.text_model:
                        return parts[1]
            except Exception:
                pass
            return None

        before = model_id()
        r = subprocess.run(["ollama", "pull", self.text_model], capture_output=True, text=True, timeout=3600)
        after = model_id()
        if r.returncode != 0:
            msg = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or ["?"]
            log(f"updates: couldn't check {self.text_model}: {msg[0][:120]}")
            return "offline"
        result = "updated" if before and after and before != after else "up to date"
        log(f"updates: {self.text_model} {result}")
        return result
