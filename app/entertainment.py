import random

JOKES = [
    "Teacher: Wi-Fi ka password? Student: Pehle attendance connect karwa dein!",
    "Phone itna loyal hai, battery low ho tab bhi warning deta hai.",
    "Gym trainer: excuses band! Main: subscription renew karwa dein pehle.",
    "Monday itna serious kyun? Sunday ki chhutti ka badla leta hai.",
    "Meri productivity aur phone ki battery — dono lunch ke baad low ho jate hain.",
]
SHAYARI = [
    "Muskurahat ka password rakho dil ke paas, khushiyan khud login hongi.",
    "Chai, dost aur sukoon — perfect combo!",
    "Raat ki khamoshi mein sitare kehte hain, umeed rakho to raste milte hain.",
]
RIDDLES = [
    ("Jitna sukhta hai utna geela hota hai?", "Towel."),
    ("Aapki cheez, doosre zyada use karte hain?", "Aapka naam."),
    ("Daant hain magar kaat nahi sakta?", "Comb."),
    ("Pankh nahi phir bhi urta hai?", "Waqt."),
]
QUIZ = [
    ("Pakistan ka national flower? A) Rose B) Jasmine C) Sunflower", "B — Jasmine."),
    ("Red Planet kaun sa hai? A) Mars B) Venus C) Saturn", "A — Mars."),
    ("Ocean ka sab se bara? A) Atlantic B) Indian C) Pacific", "C — Pacific."),
    ("Ek week mein kitne din? A) 5 B) 7 C) 9", "B — 7."),
]
TRUTHS = [
    "Aisi kaunsi choti si baat hai jo tumhara mood instantly acha kar deti hai?",
    "Tumhari sab se funny school memory kya hai?",
    "Kaunsi skill seekhna chahte ho?",
    "Aakhri baar dil se kab hase thay?",
]
DARES = [
    "Kisi dost ko ek sincere compliment bhejo.",
    "Apne aas paas ki ek cheez ka funny caption banao.",
    "30 seconds ka happy dance karo.",
    "Kisi ko thank-you message bhejo.",
]
WOULD_YOU_RATHER = [
    "Hamesha 10 minute early pohanchna ya hamesha 5 minute late?",
    "Ek saal free travel ya ek saal free food?",
    "Mind read karna ya future ka ek din dekhna?",
]
NEVER_HAVE_I_EVER = [
    "Kabhi message bhej kar foran delete kiya hai?",
    "Kabhi kisi ko wave kiya jo tumhein jaanta hi nahi tha?",
    "Kabhi room mein ja kar bhool gaye ke kyun aaye thay?",
]


def help_text():
    return (
        "🎉 JUST ENTERTAINMENT MENU\n"
        "/joke — funny joke\n/shayari — poetry\n/riddle — paheli\n/answer — paheli ka jawab\n"
        "/quiz — quiz question\n/truth — truth prompt\n/dare — safe dare\n"
        "/wyr — would you rather\n/never — never have I ever\n/fact — random fact\n"
        "/motivate — motivation\n/roast — friendly roast\n/pickup — clean pickup line\n"
        "/caption — social caption\n/quote — quote\n/coin — toss\n/dice — roll dice\n"
        "/8ball [question] — magic answer\n/rate [thing] — fun rating\n"
        "/choose option 1 | option 2 — random choice\n/ship name1 | name2 — fun compatibility\n"
        "/compliment — compliment\n/goodmorning — morning wish\n/goodnight — night wish\n/help — menu"
    )


def reply(text):
    raw = text.strip()
    command_line = raw.lstrip("/")
    parts = command_line.split(maxsplit=1)
    command = parts[0].casefold() if parts else ""
    argument = parts[1].strip() if len(parts) > 1 else ""

    if command in ("joke", "latifa", "mazak"):
        return "😂 " + random.choice(JOKES)
    if command in ("shayari", "poetry", "sher"):
        return "🌹 " + random.choice(SHAYARI)
    if command in ("riddle", "paheli"):
        question, _ = random.choice(RIDDLES)
        return "🧩 " + question + "\n/answer se ek paheli ka jawab dekho."
    if command in ("answer", "jawab"):
        return "💡 " + random.choice(RIDDLES)[1]
    if command in ("truth", "truth-or-dare"):
        return "💬 Truth: " + random.choice(TRUTHS)
    if command == "dare":
        return "🔥 Dare: " + random.choice(DARES)
    if command == "quiz":
        question, _ = random.choice(QUIZ)
        return "🧠 " + question + "\nJawab A, B ya C likho."
    if command in ("fact", "funfact"):
        return "🌍 " + random.choice([
            "Octopus ke teen hearts hote hain.",
            "Honey bees ek doosre ko dance se directions batati hain.",
            "Venus par ek din uske ek saal se lamba hota hai.",
        ])
    if command in ("motivate", "motivation"):
        return "✨ Choti progress bhi progress hai. Aaj ka ek step kal ka confidence banega."
    if command == "roast":
        return "😏 Tum itne busy ho ke tumhara calendar bhi tumse appointment leta hai."
    if command in ("pickup", "pickup-line"):
        return "😉 Tum Wi-Fi ho kya? Tumhare paas aate hi connection strong ho jata hai."
    if command == "caption":
        return "📸 Good vibes, better stories, unforgettable moments ✨"
    if command == "quote":
        return "🌟 Be the reason someone smiles today."
    if command == "coin":
        return "🪙 " + random.choice(["Heads", "Tails"])
    if command in ("dice", "roll"):
        return "🎲 " + str(random.randint(1, 6))
    if command in ("8ball", "magic"):
        return "🔮 " + random.choice([
            "Bilkul!", "Abhi chances achay hain.", "Dobara poochna.", "Mushkil lag raha hai."
        ])
    if command == "rate":
        subject = argument or "your vibe"
        return f"📊 {subject[:70]} gets {random.randint(1, 100)}% — sirf fun ke liye!"
    if command == "choose":
        options = [item.strip() for item in argument.split("|") if item.strip()]
        if len(options) < 2:
            return "Usage: /choose chai | coffee"
        return "🎯 Meri choice: " + random.choice(options)[:100]
    if command == "ship":
        names = [item.strip() for item in argument.split("|") if item.strip()]
        if len(names) != 2:
            return "Usage: /ship name1 | name2"
        return f"💞 {names[0][:40]} + {names[1][:40]} = {random.randint(1, 100)}% fun compatibility!"
    if command == "wyr":
        return "🤔 Would you rather: " + random.choice(WOULD_YOU_RATHER)
    if command == "never":
        return "🙈 Never have I ever: " + random.choice(NEVER_HAVE_I_EVER)
    if command == "compliment":
        name = argument[:40]
        return f"💖 {name + ', ' if name else ''}tumhari positive energy room ka mood bright kar sakti hai."
    if command == "goodmorning":
        return "☀️ Good morning! Aaj ka din naye ideas aur achi vibes se bhara ho."
    if command == "goodnight":
        return "🌙 Good night! Rest well, kal phir naye adventures."
    if command in ("hi", "hello", "salam", "hey", "assalamualaikum"):
        return "Oye hello! 😎 /help likho aur games shuru karo."
    if command in ("help", "menu", "start"):
        return help_text()
    return None
