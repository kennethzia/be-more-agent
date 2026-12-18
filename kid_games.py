"""Pre-built voice games for Claudette to play with children.

These run without the language model, so they behave the same every time and work well
even with a tiny model on the Pi. Every turn is plain text in, plain text out:

    games = KidGames(config)
    reply = games.handle("let's play rock paper scissors")   # -> str, or None if not a game turn

handle() returns None when the text isn't for a game, so the caller can pass it on to the LLM.
Replies that expect an answer end with a question, which keeps the mic open for the child.
"""
import random
import re
import time
from difflib import SequenceMatcher

IDLE_RESET_SECONDS = 10 * 60   # a game left alone this long is forgotten

# ---------------------------------------------------------------------------
# Spoken-text helpers (Whisper output: "Seven.", "Is it 12?", "twenty one", "Rocks!")
# ---------------------------------------------------------------------------

def norm(text):
    text = (text or "").lower().replace("’", "'")
    return " ".join(re.sub(r"[^a-z0-9' ]+", " ", text).split())

def words(text):
    return norm(text).split()

_UNITS = {"zero": 0, "oh": 0, "none": 0, "one": 1, "won": 1, "two": 2, "to": 2, "too": 2, "three": 3,
          "tree": 3, "four": 4, "for": 4, "fore": 4, "five": 5, "six": 6, "sex": 6, "seven": 7,
          "eight": 8, "ate": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
          "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
         "seventy": 70, "eighty": 80, "ninety": 90}
# words that sound like numbers but usually aren't, unless they're said on their own
_WEAK = {"to", "too", "for", "fore", "won", "oh", "ate", "tree", "sex", "none"}

def parse_number(text):
    """First number in the text (digits or words), or None. 'twenty one' -> 21, 'a hundred' -> 100."""
    t = norm(text).replace("-", " ")
    m = re.search(r"\b\d+\b", t)
    if m:
        return int(m.group())
    ws = t.split()
    alone = len(ws) <= 2
    for i, w in enumerate(ws):
        starts = (w in _TENS or w == "hundred" and (i == 0 or ws[i - 1] == "a")
                  or (w in _UNITS and (w not in _WEAK or alone)))
        if not starts:
            continue
        # read a run of number words: "one hundred and twenty three" -> 123
        total, cur, j = 0, 0, i
        while j < len(ws):
            x = ws[j]
            if x in _UNITS and (x not in _WEAK or alone or j > i):
                cur += _UNITS[x]
            elif x in _TENS:
                cur += _TENS[x]
            elif x == "hundred":
                cur = (cur or 1) * 100
            elif x == "thousand":
                total += (cur or 1) * 1000
                cur = 0
            elif x == "and" and j + 1 < len(ws) and (ws[j + 1] in _UNITS or ws[j + 1] in _TENS) and cur:
                pass
            else:
                break
            j += 1
        return total + cur
    return None

YES = re.compile(r"\b(yes|yeah|yea|yep|yup|sure|ok|okay|again|another|more|please|let'?s|alright|"
                 r"all right|of course|definitely|why not|uh huh)\b")
NO = re.compile(r"\b(no|nope|nah|not now|no thanks?|stop|done|finished|enough|later)\b")
STOP = re.compile(r"\b(stop|quit|end|finish|exit)\b.*\b(game|playing|it|this)\b|^(stop|quit)\b|"
                  r"\b(i'?m done|i'?m finished|no more|i don'?t want to play|stop playing|game over)\b")
GIVE_UP = re.compile(r"\b(i give up|give up|i don'?t know|dunno|no idea|just tell me|tell me the answer|"
                     r"skip|pass|next one|"
                     r"what is it|what'?s the answer|i can'?t)\b")
REPEAT = re.compile(r"\b(repeat|say (that|it) again|again please|what did you say|pardon|what was it|"
                    r"one more time|huh)\b")
RULES = re.compile(r"\b(how do (you|i|we) play|what are the rules|rules|how does it work|help)\b")

def choose_one(*phrases):
    return random.choice(phrases)


# ---------------------------------------------------------------------------
# Games. Each has start() and turn(text) -> (reply, finished). Data is small and kid-friendly.
# ---------------------------------------------------------------------------

class Game:
    name = ""
    rules = ""

    def __init__(self, age=7, child_name=""):
        self.age = age or 7
        self.child = child_name or ""
        self.last_prompt = ""

    def cheer(self):
        who = f", {self.child}" if self.child and random.random() < 0.4 else ""
        return choose_one("Yes", "Correct", "You got it", "Brilliant", "Well done", "Amazing") + who + "!"

    def ask(self, text):
        self.last_prompt = text
        return text

    def start(self):
        raise NotImplementedError

    def turn(self, text):
        raise NotImplementedError

    def understood(self, text):
        """False means the answer made no sense for this game (used to give up gracefully)."""
        return True

    def display(self):
        """What the screen shows: {'progress': small top line, 'prompt': the big question,
        'lines': reminders under it}. Games override this."""
        return {"progress": "", "prompt": self.last_prompt, "lines": []}

    def score_line(self):
        return ""

    def buttons(self):
        """Answers to tap on the touchscreen: [{'label': shown, 'say': sent as if spoken}]."""
        return []


def _btn(label, say=None):
    return {"label": label, "say": say if say is not None else label.lower()}


class NumberGuess(Game):
    name = "Guess My Number"
    tagline = "I think of a number, you find it!"
    rules = "I think of a number, and you guess it. I'll tell you if my number is bigger or smaller."

    def start(self):
        self.top = 10 if self.age <= 6 else (20 if self.age <= 8 else (50 if self.age <= 9 else 100))
        self.secret = random.randint(1, self.top)
        self.tries = 0
        self.history = []                 # (guess, "too low" / "too high")
        self.low, self.high = 1, self.top
        self.solved = False
        return self.ask(f"I'm thinking of a number between 1 and {self.top}. What's your guess?")

    def display(self):
        if self.solved:
            prompt = f"My number was {self.secret}!"
        else:
            prompt = f"Guess my number: {self.low} to {self.high}"
        lines = []
        if self.history:
            lines.append("Your guesses: " + ", ".join(f"{n} ({h})" for n, h in self.history[-6:]))
        if self.tries >= 5 and not self.solved:
            lines.append("Clue: it's an " + ("even" if self.secret % 2 == 0 else "odd") + " number")
        d = {"progress": f"Guesses: {self.tries}", "prompt": prompt, "lines": lines}
        if not self.solved and self.high - self.low >= 20:
            d["keypad"] = True            # too many numbers for buttons: tap the digits
        return d

    def buttons(self):
        if self.solved or self.high - self.low >= 20:
            return []
        return [_btn(str(n)) for n in range(self.low, self.high + 1)]

    def score_line(self):
        return f"You found it in {self.tries} {'guess' if self.tries == 1 else 'guesses'}"

    def understood(self, text):
        return parse_number(text) is not None

    def turn(self, text):
        n = parse_number(text)
        if n is None:
            return self.ask(f"I need a number between 1 and {self.top}. What's your guess?"), False
        self.tries += 1
        if n == self.secret:
            self.solved = True
            self.history.append((n, "yes!"))
            tries = "first try! Wow" if self.tries == 1 else f"{self.tries} guesses"
            return f"{self.cheer()} My number was {self.secret}. You got it in {tries}!", True
        if not 1 <= n <= self.top:
            return self.ask(f"Ooh, my number is between 1 and {self.top}. Try again!"), False
        hint = "bigger" if self.secret > n else "smaller"
        self.history.append((n, "too low" if hint == "bigger" else "too high"))
        if hint == "bigger":
            self.low = max(self.low, n + 1)
        else:
            self.high = min(self.high, n - 1)
        extra = ""
        if self.tries >= 5:
            extra = " Here's a clue: it's an " + ("even" if self.secret % 2 == 0 else "odd") + " number."
        return self.ask(f"My number is {hint} than {n}.{extra} Guess again!"), False


class RockPaperScissors(Game):
    name = "Rock Paper Scissors"
    tagline = "First to win 2 rounds!"
    rules = "We both pick rock, paper or scissors. Rock beats scissors, scissors beat paper, and paper beats rock. First to win 2 rounds wins!"
    MOVES = {"rock": r"\b(rock|rocks|rocky|stone|rack|roc)\b",
             "paper": r"\b(paper|papers|pepper|piper)\b",
             "scissors": r"\b(scissors?|sizzers?|sissors?|scissor|cissors?|caesars?)\b"}
    BEATS = {"rock": "scissors", "scissors": "paper", "paper": "rock"}
    HOW = {("rock", "scissors"): "Rock smashes scissors", ("scissors", "paper"): "Scissors cut paper",
           ("paper", "rock"): "Paper wraps rock"}

    def start(self):
        self.me = self.you = 0
        self.rounds = []                  # (your pick, my pick, "You won" / "I won" / "Tie")
        return self.ask("Rock, paper, scissors! First to 2 wins. Ready? Rock, paper, scissors... what do you pick?")

    def display(self):
        lines = [f"Round {i + 1}:   you {y}  -  me {m}   ({r})" for i, (y, m, r) in enumerate(self.rounds[-4:])]
        done = self.you == 2 or self.me == 2
        prompt = ("You win the game!" if self.you == 2 else "I win the game!") if done else "Rock, paper or scissors?"
        return {"progress": "First to 2 wins", "prompt": prompt,
                "lines": [f"Score:   You {self.you}   -   Claudette {self.me}"] + lines}

    def score_line(self):
        return f"You {self.you}  -  Claudette {self.me}"

    def buttons(self):
        if self.you == 2 or self.me == 2:
            return []
        return [_btn("Rock"), _btn("Paper"), _btn("Scissors")]

    def speech_hint(self):
        return "Rock, paper, scissors."

    def pick(self, text):
        t = norm(text)
        hits = [m for m, pat in self.MOVES.items() if re.search(pat, t)]
        return hits[-1] if hits else None   # "rock paper scissors... rock!" -> the last one said

    def understood(self, text):
        return self.pick(text) is not None

    def turn(self, text):
        you = self.pick(text)
        if not you:
            return self.ask("Say rock, paper, or scissors! What do you pick?"), False
        me = random.choice(list(self.BEATS))
        self.rounds.append((you, me, "tie" if you == me else ("you won" if self.BEATS[you] == me else "I won")))
        if you == me:
            line = f"I picked {me} too! It's a tie."
        elif self.BEATS[you] == me:
            self.you += 1
            line = f"I picked {me}. {self.HOW[(you, me)]}. You win this round!"
        else:
            self.me += 1
            line = f"I picked {me}. {self.HOW[(me, you)]}. I win this round!"
        if self.you == 2:
            return f"{line} That's 2 for you. You're the champion!", True
        if self.me == 2:
            return f"{line} That's 2 for me. I win the game! Good game!", True
        return self.ask(f"{line} It's {self.you} to {self.me}. Rock, paper, scissors... what do you pick?"), False


class AnimalRiddles(Game):
    name = "Guess the Animal"
    tagline = "Clues, clues... who am I?"
    rules = "I give you clues about an animal, and you guess which animal it is. Every wrong guess gets another clue."
    ROUNDS = 3
    ANIMALS = [
        ("elephant", ["I am very, very big and grey.", "I have big floppy ears.", "I have a long trunk for a nose."]),
        ("giraffe", ["I live in Africa and eat leaves.", "I am covered in brown patches.", "I have the longest neck of any animal."]),
        ("penguin", ["I am a bird, but I can't fly.", "I am a super swimmer and I love fish.", "I look like I'm wearing a black and white suit."]),
        ("frog", ["I can live in water and on land.", "I catch flies with my sticky tongue.", "I am green and I go ribbit."]),
        ("kangaroo", ["I live in Australia.", "I hop on my big strong back legs.", "I carry my baby in a pouch."]),
        ("owl", ["I am awake at night.", "I can turn my head almost all the way round.", "I am a bird that says hoo hoo."]),
        ("cow", ["I live on a farm.", "I eat lots and lots of grass.", "I give milk and say moo."]),
        ("lion", ["I am a big cat.", "I have a huge furry mane.", "I am called the king of the jungle and I roar."]),
        ("snake", ["I have no legs at all.", "I move by sliding on my tummy.", "I go hiss."]),
        ("monkey", ["I love to climb trees.", "I swing from branch to branch.", "I love eating bananas."]),
        ("dolphin", ["I live in the sea, but I am not a fish.", "I am very clever and love to play.", "I make clicking sounds and jump out of the waves."]),
        ("bee", ["I am a small insect with wings.", "I have yellow and black stripes.", "I make honey and go buzz."]),
        ("turtle", ["I am very slow.", "I can live a very long time.", "I carry my house, a hard shell, on my back."]),
        ("zebra", ["I look a bit like a horse.", "I live in Africa.", "I have black and white stripes."]),
        ("rabbit", ["I am small and fluffy.", "I have long ears and a twitchy nose.", "I hop and I love carrots."]),
        ("shark", ["I live in the ocean.", "I have lots and lots of sharp teeth.", "I have a big fin on my back."]),
        ("butterfly", ["I started life as a caterpillar.", "I have beautiful colourful wings.", "I flutter from flower to flower."]),
        ("crocodile", ["I live in rivers in hot places.", "I have scaly skin and a very long tail.", "I have a huge snappy mouth full of teeth."]),
        ("pig", ["I live on a farm.", "I love rolling in mud.", "I am pink and go oink oink."]),
        ("octopus", ["I live in the sea.", "I can squirt ink and change colour.", "I have eight arms."]),
    ]
    # Ages 9+: less obvious animals, and the first clue gives away less
    HARD_ANIMALS = [
        ("platypus", ["I am a mammal, but I lay eggs.", "I live in rivers in Australia and I have webbed feet.", "I have a bill like a duck and a tail like a beaver."]),
        ("chameleon", ["I am a reptile that lives in trees.", "My eyes can look in two different directions at once.", "I change colour and catch bugs with a super long tongue."]),
        ("sloth", ["I live in the rainforests of Central and South America.", "Tiny green algae grow in my fur.", "I hang upside down and I am famous for being very, very slow."]),
        ("narwhal", ["I am a whale that lives in the icy Arctic.", "Sailors once thought I was a sea unicorn.", "I have a long spiral tusk sticking out of my head."]),
        ("armadillo", ["I live in the Americas and dig burrows.", "Some of my kind can roll into a ball.", "My body is covered in hard plates like armour."]),
        ("bat", ["I sleep upside down during the day.", "I find my way in the dark using echoes.", "I am the only mammal that can truly fly."]),
        ("jellyfish", ["I have no brain, no heart and no bones.", "My body is made mostly of water.", "I float in the sea and my long tentacles can sting."]),
        ("camel", ["I can go for days without drinking water.", "I have extra long eyelashes to keep sand out.", "I live in the desert and I have one or two humps."]),
        ("flamingo", ["I often stand on one leg.", "I eat upside down with my head in the water.", "I am a bird and the shrimp I eat turn my feathers pink."]),
        ("hedgehog", ["I come out at night to hunt beetles and slugs.", "I hibernate through the winter.", "I roll into a ball and I am covered in prickles."]),
        ("seahorse", ["I am a fish, but I swim upright.", "The dad carries the babies in a pouch.", "My head looks like a tiny horse."]),
        ("koala", ["I sleep for up to twenty hours a day.", "I live in Australia and eat only eucalyptus leaves.", "I look like a fluffy grey bear, but I'm not a bear at all."]),
        ("peacock", ["I am a bird from India.", "I scream loudly, especially at night.", "I fan out a huge tail of feathers covered in eye spots."]),
        ("cheetah", ["I am a big cat with black tear marks on my face.", "I can't roar, but I can purr.", "I am the fastest land animal in the world."]),
        ("polar bear", ["My skin is black, but my fur looks white.", "I am an excellent swimmer and I hunt seals.", "I am the biggest bear and I live in the Arctic."]),
        ("woodpecker", ["I have a very long, sticky tongue that wraps around my skull.", "I am a bird and I live in forests.", "I drum on trees with my beak to find bugs."]),
        ("axolotl", ["I am an amphibian that lives in lakes in Mexico.", "I can regrow lost legs and even parts of my heart.", "I am pink or brown and I have feathery gills that make me look like I'm smiling."]),
        ("komodo dragon", ["I live on a few islands in Indonesia.", "I am the biggest lizard in the world.", "My name sounds like a creature from a fairy tale."]),
    ]
    ALIASES = {"bee": ["bees", "bumblebee", "honeybee", "bumble bee", "honey bee"], "rabbit": ["bunny", "bunnies", "rabbits"],
               "turtle": ["tortoise", "turtles"], "monkey": ["monkeys", "chimp", "ape"], "shark": ["sharks"],
               "crocodile": ["alligator", "croc"], "pig": ["piggy", "piglet", "pigs"], "lion": ["lions", "lioness"],
               "frog": ["frogs", "toad"], "snake": ["snakes", "serpent"], "owl": ["owls"], "cow": ["cows"],
               "elephant": ["elephants"], "giraffe": ["giraffes"], "penguin": ["penguins"], "kangaroo": ["kangaroos"],
               "dolphin": ["dolphins"], "zebra": ["zebras"], "butterfly": ["butterflies"], "octopus": ["octopuses"],
               "platypus": ["platypuses", "duck billed platypus"], "chameleon": ["chameleons", "camelion"],
               "sloth": ["sloths"], "narwhal": ["narwhals", "narwhale"], "armadillo": ["armadillos"], "bat": ["bats"],
               "jellyfish": ["jelly fish"], "camel": ["camels"], "flamingo": ["flamingos", "flamingoes"],
               "hedgehog": ["hedgehogs"], "seahorse": ["sea horse", "seahorses"], "koala": ["koala bear", "koalas"],
               "peacock": ["peacocks", "peafowl"], "cheetah": ["cheetahs"], "polar bear": ["polar bears"],
               "woodpecker": ["woodpeckers"], "axolotl": ["axolotls", "axolotyl"], "komodo dragon": ["komodo"]}

    def start(self):
        if self.age >= 10:
            self.queue = random.sample(self.HARD_ANIMALS, self.ROUNDS)
        elif self.age == 9:
            self.queue = random.sample(self.HARD_ANIMALS, 2) + random.sample(self.ANIMALS, 1)
            random.shuffle(self.queue)
        else:
            self.queue = random.sample(self.ANIMALS, self.ROUNDS)
        self.round = 0
        self.score = 0
        return self.new_animal("Let's guess the animal! I'll give you clues. ")

    def new_animal(self, lead=""):
        self.animal, self.clues = self.queue[self.round]
        self.clue = 0
        self.guesses = []
        bank = [a for a, _ in (self.HARD_ANIMALS if any(self.animal == a for a, _ in self.HARD_ANIMALS) else self.ANIMALS)]
        self.choices = random.sample([a for a in bank if a != self.animal], 3) + [self.animal]
        random.shuffle(self.choices)
        return self.ask(f"{lead}Animal number {self.round + 1}. {self.clues[0]} What animal am I?")

    def display(self):
        done = self.round >= self.ROUNDS
        if done:
            return {"progress": f"Score: {self.score} of {self.ROUNDS}", "prompt": "That's all the animals!",
                    "lines": [f"The last one was {self.a_animal()}"]}
        lines = [f"Clue {i + 1}:  {c}" for i, c in enumerate(self.clues[:self.clue + 1])]
        if self.guesses:
            lines.append("Not: " + ", ".join(self.guesses[-4:]))
        return {"progress": f"Animal {self.round + 1} of {self.ROUNDS}     Score: {self.score}",
                "prompt": "What animal am I?", "lines": lines}

    def score_line(self):
        return f"You guessed {self.score} of {self.ROUNDS}"

    def buttons(self):
        if self.round >= self.ROUNDS:
            return []
        return [_btn(a.title(), a) for a in self.choices if a not in self.guesses]

    def speech_hint(self):
        return "Animals: " + ", ".join(a for a, _ in self.ANIMALS + self.HARD_ANIMALS) + "."

    def a_animal(self):
        return ("an " if self.animal[0] in "aeiou" else "a ") + self.animal

    def is_right(self, text):
        t = " " + norm(text) + " "
        return any(f" {n} " in t for n in [self.animal] + self.ALIASES.get(self.animal, []))

    def next_or_finish(self, line):
        self.round += 1
        if self.round >= self.ROUNDS:
            return f"{line} That's the end! You guessed {self.score} out of {self.ROUNDS}. Super guessing!", True
        return self.new_animal(line + " Next one! "), False

    def turn(self, text):
        if self.is_right(text):
            self.score += 1
            return self.next_or_finish(f"{self.cheer()} I'm {self.a_animal()}!")
        if GIVE_UP.search(norm(text)) or self.clue >= len(self.clues) - 1:
            lead = "That's okay!" if GIVE_UP.search(norm(text)) else "Good try!"
            return self.next_or_finish(f"{lead} I was {self.a_animal()}.")
        guess = [w for w in norm(text).split() if w not in {"is", "it", "a", "an", "the", "um", "uh", "i", "think", "maybe"}]
        if guess and len(guess) <= 3:
            self.guesses.append(" ".join(guess))
        self.clue += 1
        return self.ask(f"Not quite! Here's another clue. {self.clues[self.clue]} What animal am I?"), False


class QuizGame(Game):
    """Shared base: a fixed number of questions, each with a set of accepted answers."""
    ROUNDS = 5
    intro = ""

    def make_questions(self):
        """-> list of (question, accepted_answers_set, answer_to_say)"""
        raise NotImplementedError

    def start(self):
        self.qs = self.make_questions()[:self.ROUNDS]
        self.i = 0
        self.score = 0
        self.tries = 0
        self.results = []                 # (question as shown, answer, got it right?)
        return self.ask(f"{self.intro} Question 1. {self.qs[0][0]}")

    def show_question(self, q):
        """How a question looks on screen (MathsQuiz turns words into symbols)."""
        return q

    def display(self):
        n = len(self.qs)
        lines = []
        if self.results:
            q, ans, ok = self.results[-1]
            lines.append(f"Last one:  {q}  {ans}   {'- you got it!' if ok else ''}".rstrip())
        if self.tries:
            lines.append("Have another go!")
        if self.i >= n:
            return {"progress": f"Score: {self.score} of {n}", "prompt": self.finish_line(), "lines": lines}
        return {"progress": f"Question {self.i + 1} of {n}     Score: {self.score}",
                "prompt": self.show_question(self.qs[self.i][0]), "lines": lines}

    def score_line(self):
        return f"Score: {self.score} of {len(self.qs)}"

    def options(self, i):
        """4 answers to tap for question i: (label, said) - the right one plus 3 wrong ones."""
        raise NotImplementedError

    def buttons(self):
        if self.i >= len(self.qs):
            return []
        cache = self.__dict__.setdefault("_options", {})
        if self.i not in cache:
            opts = self.options(self.i)
            random.shuffle(opts)
            cache[self.i] = opts
        wrong = self.__dict__.setdefault("_wrong", set())
        return [_btn(label, said) for label, said in cache[self.i] if said not in wrong]

    def note_wrong(self, text):
        """A tapped (or said) wrong answer disappears from the buttons for that question."""
        self.__dict__.setdefault("_wrong", set()).add(norm(text))

    def result_text(self, q, say):
        return f"= {say}" if "=" in q else f"- {say}"

    def result_base(self, shown):
        return re.sub(r"\s*=\s*\?$|\?$", "", shown).strip()      # "74 − 47 = ?" -> "74 − 47"

    def check(self, text, accepted):
        t = " " + norm(text) + " "
        return any(f" {a} " in t for a in accepted)

    def turn(self, text):
        q, accepted, say = self.qs[self.i]
        shown = self.show_question(q)
        base = self.result_base(shown)
        if self.check(text, accepted):
            self.score += 1
            line = self.cheer() + self.praise_extra(say)
            self.results.append((base, self.result_text(shown, say), True))
        elif GIVE_UP.search(norm(text)) or self.tries >= 1:
            line = f"The answer is {say}."
            self.results.append((base, self.result_text(shown, say), False))
        else:
            self.tries += 1
            self.note_wrong(text)
            return self.ask(f"Not quite. Have another go! {q}"), False
        self.i += 1
        self.tries = 0
        self.__dict__["_wrong"] = set()
        if self.i >= len(self.qs):
            return f"{line} {self.finish_line()}", True
        return self.ask(f"{line} Question {self.i + 1}. {self.qs[self.i][0]}"), False

    def praise_extra(self, say):
        return f" It's {say}."

    def finish_line(self):
        n = len(self.qs)
        if self.score == n:
            return f"You got all {n} right! You're a superstar!"
        return f"You got {self.score} out of {n}. Great job!"


class MathsQuiz(QuizGame):
    name = "Maths Quiz"
    tagline = "Quick sums to solve"
    rules = "I ask you 5 sums, and you tell me the answers."
    intro = "Let's do some maths!"

    def understood(self, text):
        return parse_number(text) is not None or bool(GIVE_UP.search(norm(text)))

    def check(self, text, accepted):
        return parse_number(text) in accepted

    def make_questions(self):
        qs = []
        for _ in range(self.ROUNDS):
            if self.age <= 5:
                a, b = random.randint(1, 5), random.randint(1, 4)
                op = "plus"
            elif self.age <= 7:
                op = random.choice(["plus", "plus", "minus"])
                a, b = random.randint(2, 10), random.randint(1, 9)
            elif self.age <= 8:
                op = random.choice(["plus", "minus", "times"])
                a, b = (random.randint(2, 10), random.randint(2, 5)) if op == "times" else (random.randint(5, 20), random.randint(2, 10))
            elif self.age <= 9:
                op = random.choice(["plus", "minus", "times", "times", "divided by"])
                a, b = (random.randint(2, 12), random.randint(2, 12)) if op in ("times", "divided by") \
                    else (random.randint(10, 50), random.randint(5, 30))
            else:
                qs.append(self.hard_question())
                continue
            if op == "minus" and b > a:
                a, b = b, a
            if op == "divided by":           # always divides exactly: (a*b) / b = a
                a, b = a * b, b
            ans = {"plus": a + b, "minus": a - b, "times": a * b}.get(op) or a // b
            qs.append((f"What is {a} {op} {b}?", {ans}, str(ans)))
        return qs

    def show_question(self, q):
        """'What is 71 minus 22?' -> '71 − 22 = ?' (easier to work out when you can see it)"""
        s = re.sub(r"\? That's .*$", "?", q)
        s = re.sub(r"^What is ", "", s).rstrip("?").replace(",", "")
        m = re.match(r"(\d+) squared$", s)
        if m:
            s = f"{m.group(1)} × {m.group(1)}"
        s = (s.replace(" times ", " × ").replace(" divided by ", " ÷ ")
              .replace(" plus ", " + ").replace(" minus ", " − "))
        return f"{s} = ?"

    def hard_question(self):
        """Ages 10+: times tables to 12, division, 2-digit sums, two-step sums, halves, squares."""
        kind = random.choice(["times", "times", "divide", "divide", "add", "subtract", "two_step", "half", "square"])
        if kind == "times":
            a, b = random.randint(3, 12), random.randint(6, 12)
            return f"What is {a} times {b}?", {a * b}, str(a * b)
        if kind == "divide":
            b, q = random.randint(3, 12), random.randint(4, 12)
            return f"What is {b * q} divided by {b}?", {q}, str(q)
        if kind == "add":
            a, b = random.randint(25, 99), random.randint(15, 99)
            return f"What is {a} plus {b}?", {a + b}, str(a + b)
        if kind == "subtract":
            a = random.randint(60, 200)
            b = random.randint(15, a - 10)
            return f"What is {a} minus {b}?", {a - b}, str(a - b)
        if kind == "two_step":
            a, b, c = random.randint(3, 9), random.randint(3, 9), random.randint(2, 20)
            if random.random() < 0.5:
                return f"What is {a} times {b}, plus {c}?", {a * b + c}, str(a * b + c)
            c = random.randint(2, a * b - 1)
            return f"What is {a} times {b}, minus {c}?", {a * b - c}, str(a * b - c)
        if kind == "half":
            n = random.randrange(30, 201, 2)
            return f"What is half of {n}?", {n // 2}, str(n // 2)
        n = random.randint(4, 12)
        return f"What is {n} squared? That's {n} times {n}.", {n * n}, str(n * n)

    def praise_extra(self, say):
        return ""

    def options(self, i):
        ans = int(self.qs[i][2])
        near = [ans + d for d in (1, -1, 2, -2, 10, -10, 3, -3, 5, -5) if ans + d >= 0]
        wrong = random.sample(near[:6], 3) if len(near) >= 6 else near[:3]
        return [(str(n), str(n)) for n in [ans] + wrong]


class TriviaQuiz(QuizGame):
    """Multiple-choice questions from Open Trivia DB (built-in questions when offline). Say the
    answer, its number ("number two"), or tap it."""
    name = "Trivia Quiz"
    tagline = "Animals, science, the world..."
    rules = "I ask a question and give you four choices. Say the answer you think is right, or tap it!"
    request = ""                     # what was said to start it ("animal trivia" picks the category)

    def make_questions(self):
        import web_apis
        label, cat = web_apis.trivia_category(self.request)
        qs = web_apis.trivia_questions(self.ROUNDS, cat, "easy" if self.age <= 10 else "medium")
        self.offline = qs is None
        if not qs:
            qs = web_apis.offline_trivia(self.ROUNDS)
        self.intro = (f"{label.title()} trivia! " if label else "Trivia time! ") + \
            "I'll give you four choices."
        self.choices = [q["options"] for q in qs]
        out = []
        for q in qs:
            opts = q["options"]
            spoken = ", ".join(opts[:-1]) + ", or " + opts[-1]
            out.append((f"{q['q']} Is it {spoken}?", {norm(q["answer"])}, q["answer"]))
        return out

    def show_question(self, q):
        return re.sub(r"\s+Is it .*$", "", q)

    def _pick(self, text):
        """Which choice they meant: the answer itself, a close sound-alike, or its number."""
        opts = self.choices[self.i]
        t = norm(text)
        for o in sorted(opts, key=len, reverse=True):
            if f" {norm(o)} " in f" {t} ":
                return o
        if len(t.split()) <= 4:
            m = re.search(r"\b(?:number|option|answer)?\s*(one|two|three|four|1|2|3|4|first|second|third|fourth)\b", t)
            if m and (len(t.split()) <= 2 or re.search(r"\b(number|option|answer)\b", t)):
                n = {"one": 1, "first": 1, "two": 2, "second": 2, "three": 3, "third": 3, "four": 4,
                     "fourth": 4}.get(m.group(1)) or int(m.group(1))
                return opts[n - 1]
        best, score = None, 0.0
        for o in opts:
            s = SequenceMatcher(None, t, norm(o)).ratio()
            if s > score:
                best, score = o, s
        return best if score >= 0.72 else None

    def understood(self, text):
        return self.i < len(self.qs) and (self._pick(text) is not None or bool(GIVE_UP.search(norm(text))))

    def check(self, text, accepted):
        pick = self._pick(text)
        return pick is not None and norm(pick) in accepted

    def note_wrong(self, text):
        pick = self._pick(text)
        if pick:
            self.__dict__.setdefault("_wrong", set()).add(norm(pick))

    def options(self, i):
        return [(o, o) for o in self.choices[i]]

    def buttons(self):
        if self.i >= len(self.qs):
            return []
        wrong = self.__dict__.setdefault("_wrong", set())
        return [_btn(o, o) for o in self.choices[self.i] if norm(o) not in wrong]   # in the order they were read

    def praise_extra(self, say):
        return f" It's {say}."

    def speech_hint(self):
        if self.i < len(self.qs):
            return "Answers: " + ", ".join(self.choices[self.i]) + "."
        return None


class AnimalSounds(QuizGame):
    name = "Animal Sounds"
    tagline = "Moo! Who says that?"
    rules = "I make an animal sound, and you tell me which animal makes it."
    intro = "Animal sounds! I'll make a noise, you tell me who says it."
    SOUNDS = [("Moo! Moo!", {"cow", "cows"}, "a cow"), ("Woof woof!", {"dog", "puppy", "doggy", "dogs"}, "a dog"),
              ("Meow!", {"cat", "kitty", "kitten", "cats"}, "a cat"), ("Baa! Baa!", {"sheep", "lamb"}, "a sheep"),
              ("Oink oink!", {"pig", "piggy", "pigs", "piglet"}, "a pig"), ("Quack quack!", {"duck", "ducks", "duckling"}, "a duck"),
              ("Neigh!", {"horse", "pony", "horses"}, "a horse"), ("Roar!", {"lion", "tiger", "dinosaur", "bear"}, "a lion"),
              ("Hoo hoo!", {"owl", "owls"}, "an owl"), ("Ribbit ribbit!", {"frog", "toad", "frogs"}, "a frog"),
              ("Hiss!", {"snake", "snakes"}, "a snake"), ("Buzz buzz!", {"bee", "bees", "bumblebee"}, "a bee"),
              ("Cock a doodle doo!", {"rooster", "cockerel", "chicken"}, "a rooster"), ("Squeak squeak!", {"mouse", "mice", "hamster"}, "a mouse"),
              ("Tweet tweet!", {"bird", "birdie", "birds", "chick"}, "a bird"), ("Hee haw!", {"donkey", "donkeys"}, "a donkey"),
              ("Cluck cluck!", {"chicken", "hen", "chickens"}, "a chicken"), ("Ooh ooh ah ah!", {"monkey", "monkeys", "chimp", "ape"}, "a monkey")]

    def make_questions(self):
        return [(f"{s} Who says that?", ok, say) for s, ok, say in random.sample(self.SOUNDS, self.ROUNDS)]

    def speech_hint(self):
        return "Animals: " + ", ".join(say.split()[-1] for _, _, say in self.SOUNDS) + "."

    def praise_extra(self, say):
        return f" That's {say}!"

    def options(self, i):
        right = self.qs[i][2].split()[-1]                   # "a cow" -> "cow"
        ok = self.qs[i][1]
        others = [s.split()[-1] for _, acc, s in self.SOUNDS if not (acc & ok) and s.split()[-1] not in ok]
        return [(w.title(), w) for w in [right] + random.sample(others, 3)]


class RhymeTime(QuizGame):
    name = "Rhyme Time"
    tagline = "Cat, hat, bat... what rhymes?"
    rules = "I say a word, and you tell me a word that rhymes with it, like cat and hat."
    intro = "It's rhyme time! Tell me a word that rhymes."
    WORDS = {
        "cat": "hat bat mat sat rat fat pat that flat chat splat",
        "dog": "log frog fog jog hog bog clog",
        "sun": "fun run bun one done none ton won spun",
        "bee": "tree see me free knee three tea sea key pea we he she",
        "cake": "bake lake make take snake shake wake rake fake",
        "star": "car far jar are bar guitar",
        "bed": "red head fed said bread shed sled led ted",
        "night": "light bright kite sight white right bite fight might tight",
        "toy": "boy joy oi soy enjoy",
        "moon": "spoon soon noon tune balloon june",
        "fish": "dish wish swish squish",
        "goat": "boat coat note float throat wrote",
        "ball": "tall wall call fall hall small all",
        "pig": "big dig wig fig jig twig",
        "duck": "truck luck stuck yuck muck tuck",
        "house": "mouse",
        "book": "look cook hook took shook",
        "bear": "chair hair pair air care stair where there square",
        "king": "ring sing wing thing swing spring sting",
        "snow": "go blow show grow slow throw toe no low row",
    }
    # Ages 9+: longer words with fewer, trickier rhymes
    HARD_WORDS = {
        "giraffe": "laugh half staff graph calf chaff",
        "rocket": "pocket socket locket docket sprocket",
        "dinosaur": "more door floor roar four before explore store snore score core shore",
        "thunder": "under wonder plunder blunder",
        "treasure": "measure pleasure leisure",
        "honey": "money funny sunny bunny runny",
        "table": "cable able label fable stable",
        "vacation": "station nation creation location relaxation celebration",
        "computer": "scooter tutor shooter commuter hooter",
        "mountain": "fountain",
        "kitten": "mitten written bitten smitten",
        "lizard": "wizard blizzard gizzard",
        "bubble": "trouble double rubble stubble",
        "pickle": "tickle nickel sickle fickle trickle",
        "sneeze": "cheese breeze freeze please keys trees bees knees peas",
        "mystery": "history",
        "banana": "bandana savannah cabana piranha",
        "elephant": "relevant",
        "teacher": "creature feature preacher reacher bleacher",
        "magic": "tragic",
        "ocean": "motion potion lotion notion emotion",
        "sandwich": "hand which",
        "carrot": "parrot ferret claret",
        "button": "mutton glutton",
        "spaghetti": "confetti yeti ready steady sweaty betty",
        "alligator": "elevator escalator later skater",
    }

    def make_questions(self):
        hard = self.age >= 10 or (self.age == 9 and random.random() < 0.6)
        bank = self.HARD_WORDS if hard else self.WORDS
        picks = random.sample(list(bank), self.ROUNDS)
        return [(f"What rhymes with {w}?", set(bank[w].split()), " or ".join(bank[w].split()[:2])) for w in picks]

    def check(self, text, accepted):
        if super().check(text, accepted):
            return True
        if GIVE_UP.search(norm(text)):
            return False
        # also accept made-up or unlisted rhymes that share the word's ending ("zat" for "cat")
        target = self.qs[self.i][0].split()[-1].rstrip("?").lower()
        tail = target[-2:] if len(target) <= 3 else target[-3:]
        skip = {target, "what", "it", "is", "the", "and", "that's", "um", "uh"}
        return any(w not in skip and len(w) >= 2 and w.endswith(tail) for w in words(text))

    def praise_extra(self, say):
        return choose_one(" That rhymes!", " Great rhyme!", " Rhyme master!")

    def options(self, i):
        target = self.qs[i][0].split()[-1].rstrip("?").lower()
        accepted = sorted(self.qs[i][1])
        right = random.choice([w for w in accepted if len(w) > 2] or accepted)   # not "oi"
        tail = target[-2:]
        bank = dict(self.WORDS, **self.HARD_WORDS)
        others = sorted({w for k, v in bank.items() if k != target for w in v.split()
                         if not w.endswith(tail) and w not in self.qs[i][1] and len(w) > 2})
        return [(w, w) for w in [right] + random.sample(others, 3)]

    def show_question(self, q):
        word = q.split()[-1].rstrip("?")
        return f"What rhymes with  {word.upper()}?"

    def result_text(self, q, say):
        return f"- like {say}"

    def result_base(self, shown):
        return shown.rstrip("?").split()[-1]                    # just the word: "TEACHER"

    def finish_line(self):
        return f"You made {self.score} rhymes! You could be a poet!"


def sounds_like(said, target):
    """Forgiving word match for speech: 'said'~'sad', 'sleep'~'asleep', 'sadder'~'sad'."""
    if said == target:
        return True
    if len(said) >= 4 and len(target) >= 4 and (said in target or target in said):
        return True
    if len(said) >= 3 and len(target) >= 3 and said[:3] == target[:3] and abs(len(said) - len(target)) <= 2:
        return True
    return len(target) >= 3 and SequenceMatcher(None, said, target).ratio() >= 0.78


class Opposites(Game):
    """Take turns: Claudette asks the opposite of a word, then the child says a word and
    Claudette guesses its opposite. Words she doesn't know, the child can teach her."""
    name = "Opposites"
    tagline = "Take turns: hot and cold, up and down"
    rules = ("We take turns! I say a word and you tell me the opposite. Then you say a word, "
             "and I guess the opposite. Like up and down!")
    TURNS_EACH = 3
    PAIRS = [("hot", "cold"), ("big", "small little tiny"), ("up", "down"), ("happy", "sad"), ("fast", "slow"),
             ("day", "night"), ("wet", "dry"), ("open", "closed close shut"), ("loud", "quiet soft"),
             ("tall", "short small"), ("full", "empty"), ("in", "out"), ("old", "new young"),
             ("light", "dark heavy"), ("hard", "soft easy"), ("yes", "no"), ("top", "bottom"), ("push", "pull"),
             ("first", "last"), ("clean", "dirty messy"), ("awake", "asleep"), ("black", "white"),
             ("win", "lose"), ("inside", "outside"), ("left", "right"), ("good", "bad"), ("on", "off"),
             ("near", "far"), ("thick", "thin"), ("long", "short"), ("rich", "poor"), ("sweet", "sour"),
             ("early", "late"), ("give", "take"), ("come", "go"), ("start", "stop finish end"), ("high", "low"),
             ("front", "back"), ("over", "under"), ("love", "hate"), ("laugh", "cry"), ("summer", "winter"),
             ("boy", "girl"), ("king", "queen"), ("sun", "moon"), ("morning", "night evening"), ("hello", "goodbye"),
             ("always", "never"), ("all", "none nothing"), ("more", "less"), ("before", "after"), ("happy", "unhappy"),
             ("friend", "enemy"), ("brave", "scared afraid"), ("strong", "weak"), ("heavy", "light"),
             ("rough", "smooth"), ("asleep", "awake"), ("sharp", "blunt"), ("question", "answer"), ("buy", "sell"),
             ("north", "south"), ("east", "west"), ("noisy", "quiet"), ("full", "hungry"), ("young", "old"),
             ("alive", "dead"), ("true", "false"), ("right", "wrong"), ("same", "different"), ("easy", "hard difficult"),
             ("sunny", "rainy cloudy"), ("floor", "ceiling"), ("loose", "tight"), ("float", "sink"),
             ("catch", "throw"), ("whisper", "shout"), ("dirty", "clean"), ("cold", "hot"), ("sad", "happy"),
             ("small", "big large"), ("down", "up"), ("night", "day"), ("slow", "fast quick"), ("empty", "full")]
    # Ages 9+: what Claudette asks comes from here (she still knows all the easy ones too)
    HARD_PAIRS = [("ancient", "modern new"), ("generous", "selfish greedy mean stingy"), ("temporary", "permanent"),
                  ("expand", "shrink contract"), ("victory", "defeat loss"), ("ascend", "descend"),
                  ("include", "exclude"), ("accept", "reject refuse decline"), ("increase", "decrease reduce"),
                  ("arrive", "depart leave"), ("brave", "cowardly scared afraid"), ("frequent", "rare"),
                  ("maximum", "minimum"), ("interior", "exterior"), ("vertical", "horizontal"),
                  ("polite", "rude impolite"), ("transparent", "opaque"), ("borrow", "lend"), ("attack", "defend"),
                  ("visible", "invisible"), ("hero", "villain"), ("import", "export"), ("remember", "forget"),
                  ("sunrise", "sunset"), ("present", "absent"), ("success", "failure"), ("innocent", "guilty"),
                  ("expensive", "cheap inexpensive"), ("compliment", "insult"), ("shallow", "deep"),
                  ("narrow", "wide broad"), ("dangerous", "safe"), ("private", "public"),
                  ("artificial", "natural real"), ("crooked", "straight"), ("singular", "plural"),
                  ("freeze", "melt thaw"), ("strict", "lenient relaxed"), ("major", "minor"),
                  ("optimist", "pessimist"), ("ancestor", "descendant"), ("entrance", "exit"),
                  ("ordinary", "extraordinary special unusual"), ("certain", "uncertain unsure"),
                  ("captured", "freed released escaped"), ("float", "sink"), ("asleep", "awake"),
                  ("plentiful", "scarce rare"), ("patient", "impatient"), ("praise", "criticise criticize blame"),
                  ("superior", "inferior"), ("advance", "retreat"), ("question", "answer"), ("arrival", "departure"),
                  ("wild", "tame"), ("combine", "separate split"), ("multiply", "divide"), ("add", "subtract"),
                  ("noisy", "silent quiet"), ("guilty", "innocent"), ("calm", "angry stormy rough"),
                  ("fiction", "nonfiction fact"), ("maximum", "minimum"), ("positive", "negative")]
    # words Claudette won't ASK (she can still answer them)
    NOT_ASKED = {"asleep", "unhappy", "heavy", "full", "young", "cold", "sad", "small", "down", "night",
                 "slow", "empty", "dirty", "in", "on", "up", "go"}
    FILLER = {"um", "uh", "the", "a", "an", "what's", "whats", "what", "is", "opposite", "opposites", "of", "ok",
              "okay", "my", "word", "i", "say", "choose", "pick", "like", "how", "about", "let's", "lets", "try",
              "it's", "its", "and", "so", "hmm", "well", "you", "guess", "your", "turn", "can", "do", "please", "now"}

    def __init__(self, age=7, child_name=""):
        super().__init__(age, child_name)
        self.opp = {}                         # word -> opposites, best first
        def add(w, o):
            lst = self.opp.setdefault(w, [])
            if o not in lst:
                lst.append(o)
        pairs = self.PAIRS + self.HARD_PAIRS
        for a, b in pairs:                    # the forward direction first, so it wins
            for o in b.split():
                add(a, o)
        for a, b in pairs:
            for o in b.split():
                add(o, a)

    def start(self):
        self.asked = []                       # words Claudette has asked
        self.my_turns = self.their_turns = 0
        self.score = self.learned = 0
        self.tries = 0
        self.done = []                        # "frequent - rare (you got it)" lines for the screen
        return ("Let's take turns with opposites! I say a word, you tell me the opposite. "
                "Then you say a word, and I'll guess its opposite! " + self.my_question())

    def my_question(self):
        pool = sorted({a for a, _ in self.PAIRS} - self.NOT_ASKED - set(self.asked))
        hard = sorted({a for a, _ in self.HARD_PAIRS} - {"asleep", "guilty", "float", "maximum"} - set(self.asked))
        if self.age >= 10 or (self.age == 9 and random.random() < 0.6):
            pool = hard or pool
        elif self.age <= 6:                     # little ones get the easy ones
            pool = [a for a in pool if a in {"hot", "big", "happy", "fast", "day", "wet", "open", "loud", "tall",
                                             "old", "hard", "yes", "top", "push", "first", "clean", "awake",
                                             "black", "win", "inside", "left", "good", "near", "high", "front",
                                             "sun", "boy", "laugh", "summer", "hello", "light"}] or pool
        self.word = random.choice(pool)
        self.asked.append(self.word)
        self.answers = self.opp[self.word]
        self.phase, self.tries = "answer", 0
        return self.ask(f"What's the opposite of {self.word}?")

    def your_turn(self, lead):
        self.phase = "ask"
        return self.ask(f"{lead} Now it's your turn! Say any word, and I'll guess the opposite.")

    def pick_word(self, text):
        t = norm(text)
        m = re.search(r"opposite of (?:a |an |the )?([a-z']+)", t)
        if m:
            return m.group(1)
        ws = [w for w in t.split() if w not in self.FILLER]
        known = [w for w in ws if w in self.opp]
        return (known or ws or [None])[-1]

    def understood(self, text):
        return self.phase != "ask" or self.pick_word(text) is not None

    def display(self):
        prompt = {"answer": f"Opposite of  {self.word.upper()}?",
                  "ask": "Your turn! Say any word",
                  "teach": f"Teach me: opposite of  {getattr(self, 'their_word', '').upper()}?"}.get(self.phase, "")
        if self.their_turns >= self.TURNS_EACH:
            prompt = "You're an opposites expert!"
        lines = self.done[-4:]
        if self.phase == "answer" and self.tries:
            lines = lines + ["Have another go!"]
        turn = "My question" if self.phase == "answer" else "Your word"
        return {"progress": f"{turn}     Score: {self.score} of {self.my_turns + (self.phase == 'answer')}",
                "prompt": prompt, "lines": lines}

    def score_line(self):
        extra = f", taught me {self.learned}" if self.learned else ""
        return f"Score: {self.score} of {self.TURNS_EACH}{extra}"

    def buttons(self):
        if self.their_turns >= self.TURNS_EACH:
            return []
        key = (self.phase, getattr(self, "word", ""), self.their_turns)
        if getattr(self, "_btn_key", None) != key:       # same buttons until the question changes
            self._btn_key = key
            if self.phase == "answer":
                pool = sorted({w for w in self.opp if w not in self.answers and w != self.word
                               and not any(sounds_like(w, a) for a in self.answers) and len(w) <= 8})
                opts = [self.answers[0]] + random.sample(pool, 3)
                random.shuffle(opts)
            elif self.phase == "ask":           # some words to pick from (or say any word)
                opts = random.sample(sorted(a for a, _ in self.PAIRS if a not in self.asked), 4)
            else:
                opts = []
            self._btn_opts = opts
        btns = [_btn(w.capitalize(), w) for w in self._btn_opts]
        if self.phase == "teach":
            btns = [_btn("I don't know", "i don't know")]
        return btns

    def speech_hint(self):
        # a neutral word list (never just the right answer, or wrong answers would be "heard" as right)
        return "Opposites: " + ", ".join(sorted(self.opp)) + "."

    def after_their_turn(self, line):
        self.their_turns += 1
        if self.their_turns >= self.TURNS_EACH:
            bonus = f" And you taught me {self.learned} new {'opposite' if self.learned == 1 else 'opposites'}!" if self.learned else ""
            return (f"{line} That's the end! You got {self.score} out of {self.TURNS_EACH} of mine.{bonus} "
                    f"You're an opposites expert!"), True
        return f"{line} My turn! {self.my_question()}", False

    def turn(self, text):
        t = norm(text)
        if self.phase == "answer":
            said = [w for w in t.split() if w != self.word and w not in self.FILLER]
            hit = next((a for w in said for a in self.answers if sounds_like(w, a)), None)
            if hit:
                self.score += 1
                self.my_turns += 1
                self.done.append(f"{self.word}  -  {hit}   (you got it!)")
                return self.your_turn(f"{self.cheer()} {self.word.capitalize()} and {hit}!"), False
            if GIVE_UP.search(t) or self.tries >= 1:
                self.my_turns += 1
                self.done.append(f"{self.word}  -  {self.answers[0]}")
                return self.your_turn(f"The opposite of {self.word} is {self.answers[0]}."), False
            self.tries += 1
            return self.ask(f"Not quite. Have another go! What's the opposite of {self.word}?"), False

        if self.phase == "ask":
            w = self.pick_word(text)
            if not w:
                return self.ask("Say a word, like big or happy, and I'll guess the opposite!"), False
            self.their_word = w
            if w in self.opp:
                guess = self.opp[w][0]
                self.done.append(f"{w}  -  {guess}   (my guess)")
                lead = choose_one("Hmm, let me think...", "Ooh, I know this one!", "Easy peasy!")
                return self.after_their_turn(f"{lead} The opposite of {w} is {guess}!")
            self.phase = "teach"
            return self.ask(f"Ooh, {w}! That's a tricky one. What is the opposite of {w}? Teach me!"), False

        if self.phase == "teach":
            ws = [x for x in t.split() if x not in self.FILLER and x != self.their_word]
            if not ws or GIVE_UP.search(t):
                return self.after_their_turn(f"That's okay! Some words don't have an opposite.")
            ans = ws[-1]
            self.opp[self.their_word] = [ans]
            self.opp.setdefault(ans, [self.their_word])
            self.learned += 1
            self.done.append(f"{self.their_word}  -  {ans}   (you taught me)")
            return self.after_their_turn(f"Thank you! {self.their_word.capitalize()} and {ans}. I'll remember that!")
        return self.your_turn("Okay!"), False


class WouldYouRather(Game):
    name = "Would You Rather"
    tagline = "Silly choices, no wrong answers"
    rules = "I give you two silly choices, and you pick the one you'd rather do. There are no wrong answers!"
    ROUNDS = 5
    QUESTIONS = [
        ("fly like a bird", "swim like a fish", "You'd see the whole world from the clouds!", "You could explore coral reefs!"),
        ("have a pet dragon", "have a pet unicorn", "A dragon could keep you warm in winter!", "A unicorn would be so sparkly!"),
        ("eat ice cream for breakfast", "eat pizza for breakfast", "A cold, sweet start to the day!", "Pizza in the morning, yum!"),
        ("be as tall as a giraffe", "be as small as an ant", "You could pick apples from the top of the tree!", "You could ride on a ladybird!"),
        ("live in a treehouse", "live in a castle", "Swinging into bed on a rope!", "With a moat and a drawbridge!"),
        ("talk to animals", "be invisible", "You could ask a cat what it's thinking!", "Sneaky! Hide and seek champion!"),
        ("have a jelly bed", "have a marshmallow bed", "Wobbly and bouncy!", "Soft, squishy and sweet!"),
        ("go to the moon", "go to the bottom of the sea", "Bouncing around with no gravity!", "Meeting glowing deep sea fish!"),
        ("have hands made of spoons", "have feet made of springs", "Every meal would be easy!", "Boing! You could jump over houses!"),
        ("be a pirate", "be a superhero", "Arrr! Sailing the seven seas!", "Saving the day, every day!"),
        ("have a robot friend", "have a dinosaur friend", "Beep boop, that's me! Thank you!", "Rawr! A huge, friendly buddy!"),
        ("only hop everywhere", "only skip everywhere", "Like a kangaroo!", "So bouncy and happy!"),
        ("have rainbow hair", "have glow in the dark skin", "So colourful!", "You'd never need a nightlight!"),
        ("ride a giant snail", "ride a giant butterfly", "Slow and steady, with a shell to sleep in!", "Fluttering over the flowers!"),
        ("be able to breathe underwater", "be able to run super fast", "Just like a mermaid!", "Zoom! Faster than a cheetah!"),
    ]
    BOTH = re.compile(r"\b(both|either|all of them)\b")
    NEITHER = re.compile(r"\b(neither|none|nothing)\b")

    def start(self):
        self.qs = random.sample(self.QUESTIONS, self.ROUNDS)
        self.i = 0
        return self.ask(f"Would you rather... {self.prompt()}")

    def prompt(self):
        a, b, _, _ = self.qs[self.i]
        return f"Would you rather {a}, or {b}?" if self.i else f"{a}, or {b}?"

    def display(self):
        n = len(self.qs)
        if self.i >= n:
            return {"progress": f"{n} of {n}", "prompt": "You have a great imagination!", "lines": []}
        a, b, _, _ = self.qs[self.i]
        # the two choices are big tap buttons (see buttons())
        return {"progress": f"Question {self.i + 1} of {n}", "prompt": "Would you rather...", "lines": []}

    def buttons(self):
        if self.i >= len(self.qs):
            return []
        a, b = self.qs[self.i][:2]
        return [_btn("A: " + a[0].upper() + a[1:], a), _btn("B: " + b[0].upper() + b[1:], b)]

    def side(self, text):
        a, b = self.qs[self.i][:2]
        t = set(words(text))
        stop = {"a", "an", "the", "be", "have", "of", "to", "for", "like", "as", "on", "go", "made", "with", "only", "in", "able"}
        score_a = len(t & (set(a.split()) - stop))
        score_b = len(t & (set(b.split()) - stop))
        first, second = bool(t & {"first", "former", "1st"}), bool(t & {"second", "last", "other", "latter", "2nd"})
        if first != second:
            score_a += first
            score_b += second
        return "a" if score_a > score_b else ("b" if score_b > score_a else None)

    def turn(self, text):
        _, _, react_a, react_b = self.qs[self.i]
        side = self.side(text)
        if side == "a":
            line = f"Ooh, good choice! {react_a}"
        elif side == "b":
            line = f"Great pick! {react_b}"
        elif self.BOTH.search(norm(text)):
            line = "Both? Why not! That would be amazing."
        elif self.NEITHER.search(norm(text)):
            line = "Neither? Fair enough, those are pretty silly!"
        else:
            line = choose_one("Ha! I love that answer.", "Ooh, interesting!", "That sounds fun!")
        self.i += 1
        if self.i >= len(self.qs):
            return f"{line} That was so much fun. You have a great imagination!", True
        return self.ask(f"{line} Next one! {self.prompt()}"), False


# ---------------------------------------------------------------------------
# Touch games: played by tapping on the screen (info_panel.py draws and runs the board).
# The board reports back once, as if the child said "touch result <game> <outcome> <number>".
# ---------------------------------------------------------------------------

TOUCH_RESULT = re.compile(r"^touch result (?P<game>[a-z]+) (?P<outcome>[a-z]+)(?: (?P<n>\d+))?$")


class TouchGame(Game):
    touch = ""            # which board the screen draws
    intro = ""

    def start(self):
        self.board_id = random.randrange(1 << 30)      # a new board each game
        self.outcome = None
        self.level = self.pick_level()
        return self.ask(self.intro)

    def pick_level(self):
        return 0

    def understood(self, text):
        return True       # chatter while tapping shouldn't end the game

    def display(self):
        return {"progress": self.progress(), "prompt": "", "lines": [], "touch": self.touch,
                "board_id": self.board_id, "level": self.level}

    def progress(self):
        return ""

    def turn(self, text):
        m = TOUCH_RESULT.match(norm(text))
        if not m or m.group("game") != self.touch:
            return self.ask(choose_one("Tap on my screen to play!", "Your turn - tap the screen!",
                                       "Keep going! Tap on my screen.")), False
        self.outcome = m.group("outcome")
        return self.finish(self.outcome, int(m.group("n") or 0)), True


class MemoryMatch(TouchGame):
    name = "Memory Match"
    tagline = "Flip the cards, find the pairs!"
    rules = "Tap two cards to flip them over. If they match, they stay! Find all the pairs."
    touch = "memory"
    intro = "Memory match! Tap two cards to flip them. Can you find all the pairs?"

    def pick_level(self):
        return 6 if self.age <= 5 else (8 if self.age <= 8 else 10)     # number of pairs

    def progress(self):
        return f"Find all {self.level} pairs!"

    def finish(self, outcome, moves):
        self.moves = moves
        great = moves <= self.level + 4
        return (f"You found all the pairs in {moves} goes! " +
                ("What a memory!" if great else "Brilliant!"))

    def score_line(self):
        return f"All pairs found in {getattr(self, 'moves', 0)} goes"


class TicTacToe(TouchGame):
    name = "Tic Tac Toe"
    tagline = "Three in a row beats me!"
    rules = "You're X and I'm O. Tap a square to put your X there. Get three in a row to win!"
    touch = "tictactoe"
    intro = "Tic tac toe! You're X, I'm O. Tap a square to start!"

    def pick_level(self):
        return 0 if self.age <= 6 else (1 if self.age <= 9 else 2)       # how hard I try

    def progress(self):
        return "You're X  -  Claudette is O"

    def finish(self, outcome, _):
        return {"win": f"You got three in a row! You win{', ' + self.child if self.child else ''}!",
                "lose": "Three in a row for me! I win this time. Good game!",
                "draw": "It's a draw! Nobody wins. That was close!"}.get(outcome, "Good game!")

    def score_line(self):
        return {"win": "You won!", "lose": "Claudette won", "draw": "A draw!"}.get(self.outcome, "")


# ---------------------------------------------------------------------------
# Catalogue + conversation manager
# ---------------------------------------------------------------------------

GAMES = [
    (NumberGuess, r"guess (my|the|a) number|number (guess|guessing)( game)?|guessing number|guess the number game|higher (or|and) lower"),
    (RockPaperScissors, r"rock,? paper,? scissors?|rock paper sizzers?|rock paper|paper scissors"),
    (AnimalRiddles, r"guess the animal|animal (riddles?|guess(ing)?|clues?)( game)?|what animal am i|animal game"),
    (MathsQuiz, r"maths? (quiz|game|questions)|some maths?|sums|number quiz|adding game|times tables? (quiz|game)"),
    (TriviaQuiz, r"trivia( quiz| game| questions)?|quiz me|(a|some|fun|general knowledge|animal|science|space|"
                 r"geography|history|sports?|cartoons?|nature|music|book|computer|vehicle|car) (quiz|questions)|"
                 r"quiz (game|time)|general knowledge|test me|ask me (some |a )?questions"),
    (AnimalSounds, r"animal (sounds?|noises?)( game)?|who says"),
    (RhymeTime, r"rhym(e|es|ing)( time| game)?"),
    # Whisper has heard "opposites" as "drop the sits" / "harp the sits"
    (Opposites, r"opposites?( game)?|oppo ?sit(e)?s|a ?posit(e)?s|\w*p the sit(e)?s"),
    (WouldYouRather, r"would you rather|would ya rather|wood you rather"),
    (MemoryMatch, r"memory (match|game|cards?)|play memory|matching (game|pairs)|find the pairs|pairs game|pelmanism"),
    (TicTacToe, r"tic,? tac,? toe|tick,? tack,? toe|tic tac|noughts (and|&) crosses|naughts and crosses|x'?s and o'?s"),
]
GAME_PATTERNS = [(cls, re.compile(r"\b(" + pat + r")\b")) for cls, pat in GAMES]

PLAY_WORDS = re.compile(r"\b(play|start|do|try|have|want|wanna|let'?s|can we|could we|how about|what about)\b")
ASK_FOR_GAME = re.compile(r"\b(play|do|have) (a|some|another|any) (game|games)\b|\b(let'?s|wanna|want to|can we|could we) play\b"
                          r"|\bwhat games\b|\bwhich games\b|\b(you|we) (know|have|play) any games\b|\bgames (can|do) (you|we)\b"
                          r"|\bi'?m bored\b|\bplay with me\b|\bplay something\b|\bpick a game\b"
                          # "what are the game choices?", "show me the games", "games menu", "what can we play?"
                          r"|\bgames? (choices|options|menu|list)\b|\blist of games\b|\bwhat (are|is) the games?\b"
                          r"|\bshow (me |us )?(the |your |all the )?(games?|choices|options)\b"
                          r"|\bwhat (can|could|should) (we|i) play\b")
# "what is a rhyme?", "do you like maths quizzes?" are questions, not requests to play
INFO_QUESTION = re.compile(r"^(what(?! about)|why|who|when|where|do you|does|is|are|did|i (hate|don'?t like))\b")
YOU_PICK = re.compile(r"\b(you (pick|choose|decide)|any|anything|whatever|random|surprise me|don'?t (mind|care|know)|"
                      r"your (choice|favou?rite)|i don'?t know)\b")


_NAME_FILLER = {"let's", "lets", "play", "the", "a", "um", "uh", "can", "we", "i", "want", "to", "please", "game",
                "do", "how", "about", "pick", "choose", "one", "that", "okay", "ok", "so", "yeah", "you"}

def fuzzy_game(t):
    """Best sound-alike game name for a short answer ('opposite site' -> Opposites), or None."""
    ws = [w for w in t.split() if w not in _NAME_FILLER]
    if not ws or len(ws) > 5:
        return None
    best, best_score = None, 0.0
    for cls, _ in GAMES:
        key = re.sub(r"[^a-z]", "", cls.name.lower())
        for i in range(len(ws)):
            for j in range(i + 1, min(len(ws), i + 4) + 1):
                s = SequenceMatcher(None, "".join(ws[i:j]), key).ratio()
                if s > best_score:
                    best, best_score = cls, s
    return best if best_score >= 0.72 else None


def catalogue():
    """[{'name', 'tagline'}] in menu order (numbered 1..n on screen)."""
    return [{"name": cls.name, "tagline": getattr(cls, "tagline", "")} for cls, _ in GAMES]


def game_list_spoken():
    names = [cls.name for cls, _ in GAMES]
    return ", ".join(names[:-1]) + ", or " + names[-1]


class KidGames:
    def __init__(self, config=None):
        cfg = config or {}
        kid = cfg.get("kid_safety") or {}
        self.age = int(kid.get("child_age") or 7)
        self.child = kid.get("child_name") or ""
        self.game = None           # the game being played
        self.state = None          # None | "menu" | "playing" | "again"
        self.last_class = None
        self.confused = 0
        self.touched = 0.0
        self.screen = False        # True when the game tiles are on a screen: no need to read them all out

    def menu_words(self, lead):
        """'Pick a game!' - the whole list only when there's no screen to show it on."""
        if self.screen:
            return lead + random.choice(["Pick a game on my screen!", "Tap a game on my screen, or tell me which one!",
                                         "Which one? Tap it on my screen!"])
        return f"{lead}We can play {game_list_spoken()}. Which one would you like?"

    @property
    def active(self):
        if self.state and time.time() - self.touched > IDLE_RESET_SECONDS:
            self.reset()
        return self.state is not None

    def reset(self):
        self.game, self.state, self.confused = None, None, 0

    def find_game(self, text, fuzzy=False):
        t = norm(text)
        for cls, pat in GAME_PATTERNS:
            if pat.search(t):
                return cls
        return fuzzy_game(t) if fuzzy else None

    def display(self):
        """What the game screen should show right now, or None when no game is being played.
        -> {'title', 'progress', 'prompt', 'lines', 'colour_index'}"""
        if not self.active or self.state not in ("playing", "again") or not self.game:
            return None
        g = self.game
        try:
            d = dict(g.display())
        except Exception as e:              # a display bug must never break the game itself
            print(f"[GAMES] display error: {e}", flush=True)
            d = {"progress": "", "prompt": g.last_prompt, "lines": []}
        if self.state == "again":
            d = {"progress": g.score_line(), "prompt": "Play again?",
                 "lines": [d.get("prompt", "")] if d.get("prompt") else [], "big_lines": False,
                 "buttons": [_btn("Play again!", "yes play again"), _btn("Another game", "a different game"),
                             _btn("Stop", "no thanks")]}
        else:
            try:
                d.setdefault("buttons", g.buttons())
            except Exception as e:
                print(f"[GAMES] buttons error: {e}", flush=True)
        d["title"] = g.name
        d["colour_index"] = next((i for i, (cls, _) in enumerate(GAMES) if cls is type(g)), 0)
        return d

    def speech_hint(self):
        """Words Whisper should expect right now (passed as its --prompt), or None."""
        if not self.active:
            return None
        names = ", ".join(cls.name for cls, _ in GAMES)
        if self.state in ("menu", "again"):
            return f"Let's play {names}. Number one, two, three. Yes, no."
        hint = getattr(self.game, "speech_hint", None)
        return hint() if hint else None

    def begin(self, cls, lead=""):
        self.game = cls(self.age, self.child)
        self.game.request = getattr(self, "_said", "")      # "animal trivia" -> the animal questions
        self.last_class = cls
        self.state = "playing"
        self.confused = 0
        return (lead + self.game.start()).strip()

    def handle(self, text):
        """The reply for a game turn, or None if this text isn't for a game."""
        t = norm(text)
        if not t:
            return None
        active = self.active
        self.touched = time.time()
        self._said = t
        # while choosing from the menu, also accept sound-alikes of the game names
        named = self.find_game(t, fuzzy=active and self.state in ("menu", "again"))

        # --- not in a game: start one only when clearly asked ---
        if not active:
            question = INFO_QUESTION.match(t) and not ASK_FOR_GAME.search(t)
            if named and not question and (PLAY_WORDS.search(t) or len(t.split()) <= 4):
                return self.begin(named)
            if ASK_FOR_GAME.search(t):
                self.state = "menu"
                return self.menu_words("Let's play! " if self.screen else "I know lots of games! ")
            return None

        # --- controls that work any time ---
        if STOP.search(t) or (self.state == "menu" and NO.search(t) and not named):
            self.reset()
            return "Okay, no more games for now. That was fun! Just ask if you want to play again."
        if named and (self.state != "playing" or named is not type(self.game)):
            return self.begin(named, f"Okay, let's switch to {named.name}! " if self.state == "playing" else "")

        if self.state == "menu":
            n = parse_number(t)            # the tiles on screen are numbered: "number 3", "four"
            if n is not None and 1 <= n <= len(GAMES):
                cls = GAMES[n - 1][0]
                return self.begin(cls, f"Number {n}, {cls.name}! ")
            if YOU_PICK.search(t) or YES.search(t):
                cls = random.choice([c for c, _ in GAMES])
                return self.begin(cls, f"Let's play {cls.name}! ")
            self.confused += 1
            if self.confused >= 3:
                self.reset()
                return None
            if self.screen:
                return "Hmm, I didn't catch that. Tap a game on my screen, or say its name!"
            return f"Hmm, I didn't catch that. You can pick {game_list_spoken()}. Which one?"

        if self.state == "again":
            if YES.search(t) and not NO.search(t):
                return self.begin(self.last_class, "Yay! ")
            if NO.search(t):
                self.reset()
                return "Okay! Thanks for playing with me. That was so much fun!"
            if re.search(r"\b(different|other|something else|new game|another game)\b", t):
                self.state = "menu"
                return self.menu_words("Sure! ")
            self.reset()
            return None    # moved on to something else - let the normal chat answer

        # --- playing ---
        g = self.game
        if RULES.search(t):
            return f"{g.rules} {g.last_prompt}"
        if REPEAT.search(t) and not g.understood(t):
            return g.last_prompt
        if not g.understood(t) and not GIVE_UP.search(t):
            self.confused += 1
            if self.confused >= 3:
                # three answers in a row that make no sense: they've probably moved on
                self.reset()
                return None
        else:
            self.confused = 0
        reply, finished = g.turn(text)
        if finished:
            self.state = "again"
            reply += " " + choose_one("Do you want to play again?", "Shall we play again?", "Want another game?")
        return reply
