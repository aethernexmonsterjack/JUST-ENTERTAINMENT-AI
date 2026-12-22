import random
JOKES=["Wi-Fi ka password? Pehle attendance connect karwa dein!","Phone itna loyal hai, battery low ho tab bhi warning deta hai."]
SHAYARI=["Muskurahat ka password rakho dil ke paas, khushiyan khud login hongi.","Chai, dost aur sukoon — perfect combo!"]
def reply(text):
 t=text.lower().strip()
 if any(x in t for x in ("joke","latifa","mazak")): return random.choice(JOKES)
 if any(x in t for x in ("shayari","poetry","sher")): return "🌹 "+random.choice(SHAYARI)
 if any(x in t for x in ("riddle","paheli")): return "🧩 Aisi kya cheez hai jo jitna sukhti hai utna geela hoti hai? (Towel!)"
 if t in ("truth or dare","tod"): return "🎲 Truth ya Dare? Choose karo!"
 if t=="truth": return "💬 Apni sab se funny memory share karo."
 if t=="dare": return "🔥 Kisi dost ko genuine compliment bhejo."
 if "quiz" in t: return "🧠 Pakistan ka national flower? A) Rose B) Jasmine C) Sunflower"
 if t in ("hi","hello","salam","hey"): return "Oye hello! 😎 Joke, shayari, riddle, quiz ya help try karo."
 if "help" in t or "menu" in t: return "🎉 Menu: joke | shayari | riddle | quiz | truth or dare"
 return None
