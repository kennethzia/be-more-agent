"""Free web services Claudette uses (no accounts, no keys, nothing personal sent):

  * Wikipedia        wiki_summary("blue whale") -> short summary + picture, Simple English first
  * Open Trivia DB   trivia_questions(5, "animals") -> multiple-choice questions (kid-safe filtered)
  * Jokes            a_joke() -> (setup, punchline) from icanhazdadjoke, with a built-in fallback list
  * TheMealDB        find_meal("pancakes") / random_meal() -> recipe with picture, ingredients and steps

Every call has a short timeout and returns None on any failure, so the caller can fall back.
"""
import html
import io
import json
import random
import re
import urllib.parse
import urllib.request

UA = "ClaudetteHomeRobot/1.0 (kids' home robot; low volume)"


def get_json(url, timeout=6, headers=None):
    h = {"User-Agent": UA, "Accept": "application/json"}
    h.update(headers or {})
    with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def get_image(url, timeout=6, max_bytes=4_000_000):
    """A picture from the web as a PIL image (or None)."""
    from PIL import Image
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=timeout) as r:
            data = r.read(max_bytes + 1)
        if len(data) > max_bytes:
            return None
        img = Image.open(io.BytesIO(data))
        img.load()
        return img.convert("RGB")
    except Exception:
        return None


# words that mean a question or joke isn't for a young child
NOT_FOR_KIDS = re.compile(r"\b(kill\w*|murder\w*|dead|death|died|die|war|wars|bomb\w*|gun\w*|weapon\w*|drug\w*|"
                          r"alcohol\w*|beer|wine|vodka|whisk(e)?y|drunk|sex\w*|naked|nude|blood\w*|suicide|torture|"
                          r"nazi\w*|hitler|terror\w*|execut\w*|prison|slave\w*|cancer|poison\w*|cigar\w*|smok\w*|"
                          r"hell|damn|stupid|fat|ugly|divorc\w*|girlfriend|boyfriend|dating|kiss\w*|"
                          r"violen\w*|gore|gory|horror|fascis\w*|extremis\w*|racis\w*|genocide|porn\w*|"
                          r"abuse\w*|rape\w*|massacre\w*|far-right|far-left|political spectrum)\b", re.I)


# ------------------------------------------------------------------------------------ Wikipedia
def _wiki_title(host, query):
    q = urllib.parse.quote(query)
    data = get_json(f"https://{host}/w/api.php?action=query&list=search&srsearch={q}&srlimit=1&format=json"
                    f"&srprop=", timeout=5)
    hits = data.get("query", {}).get("search", [])
    return hits[0]["title"] if hits else None


def wiki_summary(topic):
    """{'title', 'text' (2-3 sentences), 'image' (url or None), 'source'} for a topic, or None.
    Tries Simple English Wikipedia (written for young readers) first, then English Wikipedia."""
    for host in ("simple.wikipedia.org", "en.wikipedia.org"):
        try:
            title = _wiki_title(host, topic)
            if not title:
                continue
            page = get_json(f"https://{host}/api/rest_v1/page/summary/{urllib.parse.quote(title.replace(' ', '_'))}",
                            timeout=5)
            if page.get("type") == "disambiguation":
                continue
            text = re.sub(r"\s*\([^()]*\)", "", page.get("extract") or "")   # drop (pronunciations, dates)
            text = re.sub(r"\s+", " ", text).strip()
            if len(text) < 40:
                continue
            sentences = re.split(r"(?<=[.!?])\s+", text)
            short = ""
            for s in sentences:
                if len(short) + len(s) > 330 and short:
                    break
                short = f"{short} {s}".strip()
            img = (page.get("thumbnail") or {}).get("source") or (page.get("originalimage") or {}).get("source")
            return {"title": page.get("title") or title, "text": short, "image": img,
                    "source": "Simple Wikipedia" if host.startswith("simple") else "Wikipedia"}
        except Exception as e:
            print(f"[WIKI] {host}: {e}", flush=True)
    return None


_UNITS_SPOKEN = [(r"(\d)\s*km/h\b", r"\1 kilometres an hour"), (r"(\d)\s*mph\b", r"\1 miles an hour"),
                 (r"(\d)\s*km\b", r"\1 kilometres"), (r"(\d)\s*kg\b", r"\1 kilograms"), (r"(\d)\s*cm\b", r"\1 centimetres"),
                 (r"(\d)\s*mm\b", r"\1 millimetres"), (r"(\d)\s*m\b", r"\1 metres"), (r"(\d)\s*ft\b", r"\1 feet"),
                 (r"(\d)\s*in\b(?= (long|tall|wide|high))", r"\1 inches"), (r"(\d)\s*lb\b", r"\1 pounds"),
                 (r"(\d)\s*t\b", r"\1 tonnes"), (r"(\d)\s*°C\b", r"\1 degrees Celsius"),
                 (r"(\d)\s*°F\b", r"\1 degrees Fahrenheit"), (r"\bc\.\s*(\d)", r"about \1")]


def speakable(text):
    """'30 m long, 190 t' -> '30 metres long, 190 tonnes' (so the voice doesn't say 'tee')."""
    for pat, rep in _UNITS_SPOKEN:
        text = re.sub(pat, rep, text)
    return text


# ------------------------------------------------------------------------------------ trivia
TRIVIA_CATEGORIES = {      # Open Trivia DB category numbers, by what kids might say
    "general": 9, "general knowledge": 9, "book": 10, "books": 10, "music": 12, "science": 17, "nature": 17,
    "computer": 18, "computers": 18, "maths": 19, "math": 19, "sport": 21, "sports": 21, "geography": 22,
    "countries": 22, "history": 23, "art": 25, "animal": 27, "animals": 27, "vehicle": 28, "vehicles": 28,
    "cars": 28, "cartoon": 32, "cartoons": 32, "video game": 15, "video games": 15, "space": 17,
}
KID_CATEGORIES = [9, 17, 22, 27, 32, 21, 28]


def trivia_category(text):
    t = (text or "").lower()
    for words in sorted(TRIVIA_CATEGORIES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(words)}\b", t):
            return words, TRIVIA_CATEGORIES[words]
    return None, None


def trivia_questions(n=5, category=None, difficulty="easy"):
    """[{'q', 'answer', 'options' (shuffled, includes the answer)}] or None (offline / error)."""
    cat = category or random.choice(KID_CATEGORIES)
    url = (f"https://opentdb.com/api.php?amount={n * 3}&type=multiple&encode=url3986&category={cat}"
           + (f"&difficulty={difficulty}" if difficulty else ""))
    try:
        data = get_json(url, timeout=6)
    except Exception as e:
        print(f"[TRIVIA] {e}", flush=True)
        return None
    if data.get("response_code") != 0 and difficulty:
        return trivia_questions(n, category, None)     # not enough easy ones in that category
    out = []
    for r in data.get("results", []):
        q = html.unescape(urllib.parse.unquote(r["question"]))
        a = html.unescape(urllib.parse.unquote(r["correct_answer"]))
        wrong = [html.unescape(urllib.parse.unquote(w)) for w in r["incorrect_answers"]]
        everything = " ".join([q, a] + wrong)
        if NOT_FOR_KIDS.search(everything) or len(q) > 160 or any(len(x) > 40 for x in [a] + wrong):
            continue
        if re.search(r"\b(which of these|which of the following|all of the above|none of the above)\b", q, re.I) \
                and re.search(r"\b(not|except)\b", q, re.I):
            continue                                   # "which of these is NOT..." is hard to hear
        opts = wrong + [a]
        random.shuffle(opts)
        out.append({"q": q, "answer": a, "options": opts})
        if len(out) >= n:
            break
    return out or None


OFFLINE_TRIVIA = [
    ("What is the biggest animal in the world?", "Blue whale", ["Elephant", "Giraffe", "Great white shark"]),
    ("How many legs does a spider have?", "Eight", ["Six", "Ten", "Four"]),
    ("What planet is known as the Red Planet?", "Mars", ["Venus", "Jupiter", "Saturn"]),
    ("What do bees make?", "Honey", ["Milk", "Jam", "Butter"]),
    ("Which is the largest ocean on Earth?", "Pacific", ["Atlantic", "Indian", "Arctic"]),
    ("What gas do plants breathe in?", "Carbon dioxide", ["Oxygen", "Helium", "Nitrogen"]),
    ("How many continents are there?", "Seven", ["Five", "Six", "Eight"]),
    ("What is the fastest land animal?", "Cheetah", ["Lion", "Horse", "Greyhound"]),
    ("What is frozen water called?", "Ice", ["Steam", "Snow cone", "Glass"]),
    ("Which planet is closest to the Sun?", "Mercury", ["Earth", "Mars", "Neptune"]),
    ("What colour do you get when you mix blue and yellow?", "Green", ["Purple", "Orange", "Brown"]),
    ("How many days are in a leap year?", "366", ["365", "364", "360"]),
    ("Which animal is known as the king of the jungle?", "Lion", ["Tiger", "Gorilla", "Bear"]),
    ("What is the capital city of France?", "Paris", ["London", "Rome", "Madrid"]),
    ("What do caterpillars turn into?", "Butterflies", ["Bees", "Spiders", "Beetles"]),
    ("Which bird is famous for not being able to fly and living in the cold?", "Penguin", ["Eagle", "Parrot", "Owl"]),
    ("How many sides does a hexagon have?", "Six", ["Five", "Eight", "Seven"]),
    ("What is the tallest animal?", "Giraffe", ["Elephant", "Ostrich", "Camel"]),
]


def offline_trivia(n=5):
    out = []
    for q, a, wrong in random.sample(OFFLINE_TRIVIA, n):
        opts = wrong + [a]
        random.shuffle(opts)
        out.append({"q": q, "answer": a, "options": opts})
    return out


# ------------------------------------------------------------------------------------ jokes
FALLBACK_JOKES = [
    ("Why did the teddy bear say no to dessert?", "Because she was already stuffed!"),
    ("What do you call a sleeping dinosaur?", "A dino-snore!"),
    ("Why can't a bicycle stand up by itself?", "Because it's two tired!"),
    ("What do you call a fish with no eyes?", "A fsh!"),
    ("Why did the cookie go to the doctor?", "Because it felt crummy!"),
    ("What do you call cheese that isn't yours?", "Nacho cheese!"),
    ("How does the moon cut his hair?", "Eclipse it!"),
    ("What has ears but can't hear?", "A cornfield!"),
    ("Why are elephants never on computers?", "They're afraid of the mouse!"),
    ("What do you call a bear with no teeth?", "A gummy bear!"),
    ("Why did the robot go on vacation?", "To recharge its batteries!"),
    ("What do you call a dog magician?", "A labracadabrador!"),
]


def _split_joke(text):
    """'Why did X? Because Y.' -> ('Why did X?', 'Because Y.'); one-liners -> (text, '')."""
    text = re.sub(r"\s+", " ", text).strip()
    m = re.match(r"^(.+?\?)\s+(.+)$", text)
    if m:
        return m.group(1), m.group(2)
    return text, ""


def a_joke(seen=None):
    """(setup, punchline). Online jokes are checked for kid-safety; repeats are skipped."""
    seen = seen if seen is not None else set()
    for _ in range(4):
        try:
            data = get_json("https://icanhazdadjoke.com/", timeout=4)
            joke = (data.get("joke") or "").strip()
        except Exception as e:
            print(f"[JOKE] {e}", flush=True)
            break
        if not joke or joke in seen or len(joke) > 170 or NOT_FOR_KIDS.search(joke):
            continue
        seen.add(joke)
        return _split_joke(joke)
    fresh = [j for j in FALLBACK_JOKES if j[0] not in seen] or FALLBACK_JOKES
    j = random.choice(fresh)
    seen.add(j[0])
    return j


# ------------------------------------------------------------------------------------ TheMealDB
MEALDB = "https://www.themealdb.com/api/json/v1/1"


def _meal(m):
    ingredients = []
    for i in range(1, 21):
        name = (m.get(f"strIngredient{i}") or "").strip()
        if not name:
            continue
        amount = (m.get(f"strMeasure{i}") or "").strip()
        if re.match(r"^(to |for |as |a pinch|pinch|garnish|optional)", amount, re.I):
            ingredients.append(f"{name} ({amount.lower()})")       # "Sugar (to serve)"
        else:
            ingredients.append(f"{amount} {name}".strip())
    steps = [s.strip(" .") for s in re.split(r"\r?\n+|(?<=[.!?])\s+(?=[A-Z])", m.get("strInstructions") or "")]
    steps = [re.sub(r"^(step\s*)?\d+[.):]?\s*", "", s, flags=re.I) for s in steps]
    steps = [s for s in steps if len(s) > 3 and not re.match(r"^step\s*\d*$", s, re.I)]
    return {"name": m.get("strMeal", "").strip(), "category": m.get("strCategory") or "",
            "area": m.get("strArea") or "", "image": m.get("strMealThumb"),
            "ingredients": ingredients, "steps": steps}


def find_meal(query):
    """Best recipe for 'pancakes' / 'chicken curry', or None."""
    try:
        data = get_json(f"{MEALDB}/search.php?s={urllib.parse.quote(query)}", timeout=6)
        meals = data.get("meals") or []
        if not meals:                       # 'something with chicken' -> by main ingredient
            word = query.split()[-1]
            data = get_json(f"{MEALDB}/filter.php?i={urllib.parse.quote(word)}", timeout=6)
            hits = data.get("meals") or []
            if not hits:
                return None
            pick = random.choice(hits[:12])
            data = get_json(f"{MEALDB}/lookup.php?i={pick['idMeal']}", timeout=6)
            meals = data.get("meals") or []
        return _meal(meals[0]) if meals else None
    except Exception as e:
        print(f"[MEALDB] {e}", flush=True)
        return None


def random_meal(kind="dinner"):
    """A random idea: dinner (no desserts), dessert, or breakfast."""
    try:
        if kind in ("dessert", "breakfast"):
            data = get_json(f"{MEALDB}/filter.php?c={'Dessert' if kind == 'dessert' else 'Breakfast'}", timeout=6)
            pick = random.choice(data.get("meals") or [])
            data = get_json(f"{MEALDB}/lookup.php?i={pick['idMeal']}", timeout=6)
            return _meal(data["meals"][0])
        for _ in range(5):
            data = get_json(f"{MEALDB}/random.php", timeout=6)
            m = _meal(data["meals"][0])
            if m["category"] not in ("Dessert", "Starter", "Side"):
                return m
        return m
    except Exception as e:
        print(f"[MEALDB] {e}", flush=True)
        return None
