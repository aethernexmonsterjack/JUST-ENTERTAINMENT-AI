import random
JOKES=["Teacher: Wi-Fi ka password? Student: Pehle attendance connect karwa dein!","Phone itna loyal hai, battery low ho tab bhi warning deta hai.","Gym trainer: excuses band! Main: subscription renew karwa dein pehle.","Monday itna serious kyun? Sunday ki chhutti ka badla leta hai."]
SHAYARI=["Muskurahat ka password rakho dil ke paas, khushiyan khud login hongi.","Chai, dost aur sukoon — perfect combo!","Raat ki khamoshi mein sitare kehte hain, umeed rakho to raste milte hain."]
RIDDLES=[("Jitna sukhta hai utna geela hota hai?","Towel."),("Aapki cheez, doosre zyada use karte hain?","Aapka naam."),("Daant hain magar kaat nahi sakta?","Comb.")]
QUIZ=[("Pakistan ka national flower? A) Rose B) Jasmine C) Sunflower","B — Jasmine."),("Red Planet kaun sa hai? A) Mars B) Venus C) Saturn","A — Mars."),("Ocean ka sab se bara? A) Atlantic B) Indian C) Pacific","C — Pacific.")]
def help_text():
 return "🎉 JUST ENTERTAINMENT MENU\n/joke — funny joke\n/shayari — poetry\n/riddle — paheli\n/quiz — quiz question\n/answer — riddle answer\n/truth — truth prompt\n/dare — safe dare\n/fact — random fact\n/motivate — motivation\n/roast — friendly roast\n/pickup — clean pickup line\n/caption — social caption\n/quote — quote\n/coin — toss\n/dice — roll dice\n/8ball — ask yes/no\n/compliment — compliment\n/help — this menu"
def reply(text):
 t=text.lower().strip().lstrip("/")
 if t in ("joke","latifa","mazak"):return "😂 "+random.choice(JOKES)
 if t in ("shayari","poetry","sher"):return "🌹 "+random.choice(SHAYARI)
 if t in ("riddle","paheli"):return "🧩 "+random.choice(RIDDLES)[0]+"\n/answer se jawab dekho."
 if t in ("answer","jawab"):return "💡 "+random.choice(RIDDLES)[1]
 if t in ("truth","truth or dare"):return "💬 Truth: Aisi kaunsi choti si baat hai jo tumhara mood instantly acha kar deti hai?"
 if t=="dare":return "🔥 Dare: Kisi dost ko ek sincere compliment bhejo."
 if t=="quiz":return "🧠 "+random.choice(QUIZ)[0]+"\nJawab A, B ya C likho."
 if t in ("fact","funfact"):return "🌍 Octopus ke teen hearts hote hain."
 if t in ("motivate","motivation"):return "✨ Choti progress bhi progress hai. Aaj ka ek step kal ka confidence banega."
 if t=="roast":return "😏 Tum itne busy ho ke tumhara calendar bhi tumse appointment leta hai."
 if t in ("pickup","pickup-line"):return "😉 Tum Wi-Fi ho kya? Tumhare paas aate hi connection strong ho jata hai."
 if t=="caption":return "📸 Good vibes, better stories, unforgettable moments ✨"
 if t=="quote":return "🌟 Be the reason someone smiles today."
 if t=="coin":return "🪙 "+random.choice(["Heads","Tails"])
 if t=="dice":return "🎲 "+str(random.randint(1,6))
 if t=="8ball":return "🔮 "+random.choice(["Bilkul!","Abhi chances achay hain.","Dobara poochna.","Mushkil lag raha hai."])
 if t=="compliment":return "💖 Tumhari positive energy room ka mood bright kar sakti hai."
 if t in ("hi","hello","salam","hey","assalamualaikum"):return "Oye hello! 😎 /help likho aur games shuru karo."
 if t in ("help","menu","start"):return help_text()
 return None
