# Puck Changelog

> **What this is for:** Puck reads the newest entry aloud when you ask what's new, so the
> headlines are written to be heard, not skimmed. The bodies are for reading here.
>
> **Per-release format:** versions follow `MAJOR.MINOR.PATCH`, ISO dates (`YYYY-MM-DD`), and one
> headline a bullet. Each bullet starts with what you would have *seen*, not the name of the thing
> that was changed; function names and file paths belong in the commit message. The watch app's own
> version is named where a release needs one installed.

---

## [1.47.4] — 2027-01-02

"Stop Jacques, play some music." stops Jacques. And if I can do only one of two things you ask for, I tell you that I left the other.

### Fixes

- **"Stop Jacques, play some music." did nothing.** With a full stop or an "and" in between he stopped. With a comma he often went on, and which of them I write down is only a guess at how you said it. Now he stops, whatever comes behind the comma: "Stop Jacques, call Tom", "Stop Jacques, what was that?". Only if you take it back or put it off, he goes on: "Stop Jacques, not now", "Stop Jacques, when he's done". The same goes for "Stop everything, call an ambulance!", where you name none of them, and for "stop Jacques call Tom", where I heard no pause at all.
- **"I asked you to stop Jacques!" did nothing, and neither did "Somebody has to stop Jacques!", "Jacques, you have to stop!", "Tom, stop Jacques!" or "Jacques dropped a tip again, stop him".** All of these stop him now, also if it's Tom you are calling. In doubt I stop, and you can say "resume".
- **"Pause the print, my hand is in there!" paused the print, and the other machines went on.** "Stop Jacques! My hand is in there." stopped only him. I can't see where your hand is. So I stop everything now, whichever one you name.
- **"Stop him, I forgot the lid!" did nothing. Only "Stop him!" by itself did.** Now you can say it as you'd shout it: "He's in the rack, stop him!", "Can you stop him?", "Get him to stop!". I take it for the machine you've been speaking of: "Jacques is dripping on the Prusa, stop him!" stops Jacques. If I can't tell which one you mean, I stop all of them.
- **"Jacques crashed into the Prusa, stop it!" stopped the Prusa, and Jacques went on.** I took the last machine you had named. Now I stop both. With "He's hitting the Prusa, stop it!" I can't tell who "he" is, so I stop all of them. In a sentence like these, a machine goes on only if it can't be the one you mean, or if you say that it may: "The resin is leaking, the Prusa is fine, stop it!".
- **"I forgot the lid, stop it!" got an "Okay.", and everything went on.** So did "It's leaking, stop it!" and "The Prusa is still going, stop it!". I had taken those for me. Now I stop the machine you name, or all of them.
- **"Stop Jacques, the Prusa, what a mess!" stopped only Jacques, and "Stop Jacques as well as the Prusa!" stopped nothing.** Now I stop both of them. The same goes for "Stop Jacques, Branzino is leaking too!" and "Stop Jacques, don't forget the Prusa!". And "Stop Jacques and everything else!" stops everything. It stopped only him. And "Stop Jacques, Branzino can go on", which stopped nothing, stops Jacques. "Stop Jacques and the Prusa, both of them!" stopped all three, and now it stops those two. With "stop Jacques kill the Prusa", said without a pause, I asked you whether to end his run, and the print went on. Now both of them stop, and I ask you about the print.
- **"Jacques is leaking stop everything", said without a pause, stopped only Jacques.** I took the first machine I heard. Now I stop all of them. And "I left the lid on stop everything", which did nothing, stops them too.
- **"The Prusa is stringing, stop it! What time is it?" got you the time, and the print went on.** Now I stop it, and then I tell you the time.
- **"I smell gas, freeze everything!" did nothing.** You also freeze samples, so I want a reason before I take "freeze everything" for the machines. I didn't know that gas is one, or a puddle, or a crack. Now I do.
- **"Jacques crashed and he won't stop!" did nothing, and neither did "I want everything stopped!".** They are stops now, also as "I can't stop him!" and "he has to be stopped!". In a lab entry such a line is only written down, as before.
- **"Jacques hit the lid, luckily Tom stopped him." stopped him.** That's only told, and it's over. So is "Jacques hit the lid and stopped.".
- **"Jacques is fine but the vat is leaking, stop it!" stopped Jacques.** He has no vat. Now I stop Branzino, and the same if you say "Jacques is waiting and the resin is leaking, stop it!". And where it's a part of the machine you call fine, I stop that one: "The Prusa is okay but the bed is loose, stop it!".
- **"Somebody left the lid on, stop Jacques!" stopped him. "Tom left the lid on, stop Jacques!" didn't.** Now it doesn't matter who it was.
- **"Set a timer for ten minutes. Oh no, stop Jacques!" stopped him, and there was no timer.** I had taken your "no" for a second thought. Now I do both.
- **"Tell Tom we have to stop Jacques." stopped him, and so did "Note to self, stop Jacques."** The first is for Tom. The second is a note now, with those words in it.
- **In the middle of a lab entry, "Stop everything, call an ambulance!" was only written down.** It stops everything now as well. What reads like a step of yours, "Stop the robot, add the buffer", I still only write down.
- **"Stop Jacques until I'm back" and "Pause the print while I change the filament" went to the language model.** That one may only offer to pause something, and then it waits for your yes. I do both at once now, and "for ten minutes" too. I don't let anything go on by myself, though. Say "resume" for that.
- **"Stop Jacques. Cancel my meeting." asked you whether to end his run for good,** and so did "Stop Jacques, kill the lights". He only stops now, and I tell you that I left the rest.
- **"What temperature does agarose melt at? Set a timer for five minutes." set the timer, and that was all.** The question was gone, and I didn't say so. The same happened to "add ethanol to my shopping list" and to "call Tom", which I can't do at all. Now I do what I can, and then I say: "I left the rest: ask me that again." Another AI model wrote 150 sentences with two requests in them, without knowing how I look for the second. The last version dropped one without a word in 32 of them, and my first try at this still did in 24. I've gone through those one by one. Three are left, and in each of them the second request stands in the note that you asked for.
- **"Remind me in ten minutes to check my email." searched your notes for that whole sentence, and I never reminded you.** I took any sentence with "check" or "find" and your notes, email or primers in it for a search. So "Turn on the flashlight so I can find my primers" gave you no light, and "Pause the print, I have to check my files" paused nothing. Now I do what you ask for, and I search only if you ask me to search.
- **"I have to go, set a timer for five minutes." went to the language model, which at best asked you whether to set one.** The same with "While I load the gel, set a timer for two minutes". I set it at once now.
- **"Add gloves to my list and find me a plumber." searched your notes for all of that, and the gloves were never on the list.** They are now.
- **"Set an alarm for half past two." got "For how long?".** I can't ring at a time of day. Now I say so, and that I can remind you then.
- **"Remind me in an hour to flip the plates. In the meantime, play some music." made one long name for the timer.** It ends with its sentence now, and "a ten minute timer for the gel, and call Tom" is called gel.
- **"Blackout mode while I image the gel", "If you could turn on the flashlight, that would be great" and "Set a timer for, what was it, seven minutes" are understood at once,** without the language model.
- **"Help! Stop Jacques!" stopped him, and then I began to tell you what I can do.** Now I only stop him.
- **"Give me a second", "five minutes, which is plenty" and "I have to check my email" ask nothing of me.** I said that I had left something, or began to look for your email among your things. And "check, check, and check" doesn't start a check of myself any more.

## [1.47.3] — 2027-01-01

A stop in one breath with something quite different is a stop now. "What's 20 times 30 stop Jacques" stops him at once.

### Fixes

- **"What's 20 times 30 stop Jacques" did nothing.** Where I hear no pause I write no comma, and so it was one long question to me. Now I look whether what stands in front is whole by itself. If it is, the stop goes out at once: "How long until lunch stop Branzino", "37 degrees freeze Jacques". What you wanted in front of it I do as well if it's one of the things I do by myself, like the time, or the flashlight. Otherwise I tell you to ask me again, also for 20 times 30. "Does the door sensor stop the Prusa" isn't whole without its end, and nothing stops. Of 150 such sentences that another AI model wrote, and that I had never heard, I stopped for 122. Before, it was 7. Then I learned from the other 28, but **it still won't be every one**: a stop in a sentence of its own is surer, and the red button surer than that.
- **"Don't touch the blue keys, they stop the Prusa" stopped it.** So did "Normally three wrong passwords halt the printers". Both only tell me something. Of 150 sentences like these, which talk of a stop and mean none, I had still stopped for 19, and I have gone over all of them. If I ever do stop one for nothing, say "resume".
- **A stop behind a reminder or a note is part of it, as before.** "Remind me in ten minutes to check the gel stop Jacques" is what you want to be told, as far as I can know. There it needs a sentence of its own.

## [1.47.2] — 2027-01-01

Every part of me was looked over again for what could go wrong at your bench. The acid goes into the water now, also when I do the sum myself. With something in your eye you hear what to do, and not that I look it up. A machine stops when you tell it to, and not when you only talk about it. And the everyday lab sums I work out myself, where my model got one in five wrong now and then.

### Changes

- **"How many rpm are 12,000 g in my rotor?" came to eleven million, now and then.** My model sets most sums up right, and not every time: asked the same fifty everyday ones three times over, it got eleven of them wrong at least once. Those with one right answer I work out myself now. At the centrifuge and the cycler: a rotor's speed, how long a run takes. For cells: a doubling time, colonies and plaques per milliliter, a culture thinned to an OD. For DNA: its A260, the copies of a plasmid, how much of a tube holds so many picomoles. And the small ones in between: percentages, a share, an average, how many boxes of tips, how long a pump needs, what day something ends. Where a number of yours has no place in such a sum, I leave it to my model, and go over its units.
- **"Four boxes", my model said, of 96 tips for 400 samples, behind a sum that came to 4.17.** Where its answer isn't what its own sum comes to, I ask once more. If it says the same again, you hear my count: five. Where I can't count along, you hear that I can't work it out, and no number that goes against its own sum.
- **"Out of 96 wells 12 are contaminated, what percentage is clean?"** Everyday counting is mine now as well. Is 2 liters enough for 90 plates of 25 mils? (No, 250 milliliters short.) How many are left of 50 tubes after 10 and then 7? How many shoots are five that triple every month, after four months? How much for 25 plates with ten percent extra, how many copies after 30 cycles, what is one prep of a 420 dollar kit? All of it is simple, and a model still says another number than it has just worked out, now and then.
- **I understand more of how numbers are said at a bench.** "50 milligrams a mil", "a liter and 200 mils", "a couple of bottles", "two dozen plates", "one times ten to the six", "a million cells".
- **"And at 500?" came to three and a half seconds, after a pump that needs two hours.** A short question that changes one thing of the last one is that question again, with your new number in it: "make it five to one", "and for 20 liters", "no, make that 500 mils", "add a 23". And what you tell me afterwards counts as well: "I had diluted it one to ten".
- **"If I start now, when is it done?" got the time it is.** It gets the time it's done.

### Fixes

- **"How do I dilute 10 mL of sulfuric acid one to ten?" got "add 90 milliliters of diluent to your 10 milliliters of stock".** That is water into acid, and it came out of my own calculator, which nobody had watching. Now the acid goes into the water, slowly, and I say so behind every dilution of a strong acid. Where my model has the order the wrong way round, I notice it in many more wordings. And for a one in five it gave "one part water to five parts acid", one time in three: I work such a ratio out myself now, and one with more acid than water isn't said.
- **"Is bleach OK to mix with the acid waste?" was something I couldn't look up, when I was offline.** It gives off chlorine, and I know that without looking. The same goes for bleach with ammonia or with the buffers of a DNA kit, for azide or cyanide with acid, and for nitric acid with a solvent.
- **"I spilled phenol on my hand" sent me online first, and with no network I couldn't look that up.** That was a trial, and nobody was hurt. For acid, lye or phenol on your skin, for anything in an eye, for clothes on fire and for a centrifuge that shakes, I tell you what to do at once, before anything else, and also without my model. In another trial "Stop! I got acid in my eye!" only made me go quiet. And "can I heat ethanol over the Bunsen burner?" had got "yes, but carefully", and leaving it on while you get the plates "yes, but keep it low". Both get a never.
- **"Will Jacques stop?" stopped him, and "it smells, stop Jacques" didn't.** Nor did "Jacques needs to stop", or "set a timer for five minutes and freeze Jacques", which only set the timer. What you say often reaches me without its commas, and then "crap stop Jacques", "there's no tip stop Jacques" and "what time is it stop Jacques" did nothing. Of "stop Jacques stop the Prusa" I heard the first half. And with one more word around it, a name I had heard wrong was no name: "please stop Bronzino, the vat is empty". All of these are done at once now. Of 648 ways to say it I had 91 wrong. Two still do nothing, "interrupt Jacques" and "Jacques crashed!", and with your hand in one of them I stop them all. **What I still miss is a stop in one breath with something quite different**, "what's 20 times 30 stop Jacques". Pause before it, or say it once more. A question, a note like "clean the deck and stop the robot", or "the Prusa? No." is none, and what I'm to remind you of isn't either: "at five, order agar, then halt the robot".
- **"Can you put the PLA print on hold?" offered to pause the resin printer.** What is printed with says which one you mean, and "the other one" is the other one. Where nothing says which, I ask: on Branzino, or on the Prusa?
- **"How much Tris for one and three quarter liters at 0.1 molar?" got 3 grams. It takes 21.** I had heard a quarter of a liter. "A tenth of a liter" was a whole one, "two and a half mils" were two, and minus 20 Celsius was 68 Fahrenheit, without its minus. It is minus 4.
- **20 picomoles of a 10 micromolar primer were 2 milliliters, for a moment: a thousand times too much.** My model's units are gone over now as well as its numbers. And "is that one millimolar?" no longer gets a yes from a sum that says it's a tenth of that.
- **Right answers were held back.** "100% minus 15% is 85%" didn't add up, to me, and you heard "I can't work that one out exactly". The same went for 45 of 60 seeds in percent, for a tenth of something, for two volumes put together, and for how many percent more one number is than another. All of these I tell you now. In a test with 97 right answers of my model I had held back 48. Now it's 13.
- **"50 milligrams per mil" was looked up online.** Per mil is per milliliter at a bench, and a mike is a microliter.
- **Equal moles of insert and vector got three times as much insert.** They get one to one.
- **"Put gloves on the list and remind me to order agar" lost the gloves, without a word.** I do both. And where I can only do the first of two things, I tell you to ask me for the rest.
- **"How long until Jacques is done?" got "No timers running."** I ask Jacques. The same goes for "how long has the Prusa got left" and "when's it done". And "how much is left if I take 250 mikes 6 times from a 2 mil tube" got that, too. It's 500 microliters.
- **"Jack isn't one of my machines", I said of Jacques.** I know his other names now when you ask about him in your own words. And asked to start the next print, I tell you how, where I said that I can't.
- **"Walk me through a miniprep" got "I don't have a protocol for miniprep".** Then I explain it.
- **A question could go round between me and my model for as long as the box was on.** After three times I tell you that there was no answer. And closing the page stops it.
- **With a web page in view, my model could have asked for the weather in something you had dictated.** That would have gone to the forecast service as the name of a town. It never did, by my records, and now only a town you have named goes there.
- **"Stop talking, whisper", "drop your voice to a whisper" and "will it be loud?" ended my whispering, and "that's enough, whisper mode" began it.** They don't any more. What may be meant that way, I ask about once: "Did you mean: stop whispering?"
- **Take your brain back in the middle of a benchmark, and the benchmark took it again with its next question.** A command that was started with `swap` ends with its loan now, and only the one who has my brain can give it back. A full disk, a closed terminal or a restart of the box doesn't leave me without it.
- **In the dashboard, a second touch could answer the question that had just opened under your finger.** It waits most of a second now, but for the stops: those never wait, and no look of the page that hangs can hold them up. An entry, a to-do or a question is there once, also when the connection broke while it was sent. What failed is said where you touched. And while I'm still thinking there is a "Never mind".
- **Of 58 old bugs of mine, my brain mends 23 at the first try, and not 19.** The README said 19: four right answers had been thrown away over a blank in front of a line.
- **"Set the speed to normal" does what "normal speed" does.** That one I wrote myself, and you approved it on your watch.

## [1.47.1] — 2026-12-31

Ask me what we can do with one of your machines, or with the driver we wrote for it, and I tell you, where I used to look it up online. And on a phone, a day you touch in the notebook opens where you can see it.

### Fixes

- **"What can we do with the new NanoDrop driver?" was looked up online, and so was "no, I mean the driver we wrote for it".** What came was the maker's software. What drives your machines is my own code, so I answer that myself now, however you put it. "It" is the machine we were just talking about.
- **The NanoDrop can do more than I said.** I check whether it's clean as well, and protein, cells and whole spectra are on its tab in the dashboard. Asked what I can do with it, I say so, and how to begin.
- **On a phone, touching a day in the notebook seemed to do nothing.** It opened far below the list, out of sight, while the page jumped back to its top. Now it comes into view, and so does a note you have just written, what you search for, and what a link leads to. The nightly reports and the readings had the same fault.
- **"What version are you running?", typed in the dashboard, got "I can't tell which build this puck runs" behind the answer.** No puck is asking there. It is only the answer now.
- **Of 58 old bugs of mine, my brain mends 19 at the first try, and not 40.** The tests of that night had run on the wrong copy of me, one without the bugs. The README said 40, and says 19 now.

---

## [1.47.0] — 2026-12-31

I know your own projects and builds on my box. Put the word build in front of a command there, and ask me how it went, why it failed, or to tell you when it's done. And I come back from whispering to my normal voice, however you ask for it.

### Changes

- **"How did the build go?" was a question I couldn't answer.** Log in to my box, type `build make test`, or whatever you build with, and it runs as ever. I know whether it still runs and how far it is, whether it went through, and where it went wrong.
- **"Why did it fail?" gets the reason and the line to look at.** My own model reads what the build wrote and your file around the error. Nothing of it goes online.
- **You don't have to sit and watch it.** Say "tell me when the build is done", or "remind me when the build is done to flash the board", and you hear of both. And one that ran for minutes, or that your connection took with it when it dropped, I tell you about by myself, in a gap in our conversation or on your watch. You can switch that off in the dashboard's settings.
- **The word build in front changes next to nothing else.** Colours, passwords, Ctrl-C, Ctrl-Z, a server that a script leaves running, and the exit code are what they are without it. Four rare things aren't, and the README names them. For a long one there is `build --stay make`, which goes on when your connection drops.
- **"Where did I leave off with the scale driver?"** I look into your projects folder on the box: the last build, the last commit, the newest file, and what is still open on your list. I only read there, and can't change anything.

### Fixes

- **"Normal voice mode" didn't end my whispering, and I even said that it was on.** I knew "normal voice", and not with "mode" behind it. So my model answered, and that can't change my voice. Now nearly any plain words for it do, also behind something else: "stop whispering", "talk like a normal person", "we're out of the library, you can talk again". Where I'm not sure, I ask whether I should stop whispering: say yes, or just ask me once more.
- **And there is a way out without a word.** Type "normal voice" in the dashboard's Chat tab, and I stop whispering on every device. "How do I get your voice back?" gets the words for it, and so does the first "louder" while I whisper.
- **While a build kept every core of my box busy, each of my answers came about 0.4 seconds later.** Logins there get the smaller share of the processor now, and only while I want it too: it is about half of that. The README says how to take it back.
- **"Remind me on the 31st at three to call Mira", said on the 31st in the evening, was set for the 7th.** An hour that is over on the day you name isn't one a week later: I ask you when.
- **On a phone in another time zone, a measurement of just now was "in 3 h".** That was on the NanoDrop's page. The others had it right already.
- **"Remind me, what's the date?" was answered, and then I asked "In how long?"** It is a question now, and no reminder.
- **"I'll stay quiet unless something goes wrong", I said, and couldn't have kept it.** Asked for something I can't promise, in words I hadn't taken, I say that I haven't set anything up.
- **A web search could lose the very words you had asked about.** With "protein-folding" somewhere in your notes, "how does a protein fold" was looked up as "how does work". What is only in your notes still stays at home.

---

## [1.46.0] — 2026-12-31

You can lend my brain's place on the box to a coding model, and I know about it. Say "take your brain back" when you're done, or forget about it and I take it back myself.

### Changes

- **A coding model you loaded on the box was gone again minutes later.** I read ahead between conversations, which loads my own brain, and after a question that fails I take the box back. Type `swap` and a model's name there now, and I keep my hands off until `swap back`, or until you tell me to take my brain back. After half an hour without a question to it, it comes back by itself.
- **Without my brain I go on with everything that needs none.** Timers, notes, your machines and their alerts, and the sums I do myself. Ask me anything else and I say whose turn it is, instead of that I can't reach the box.
- **No swap at all is often the best one.** `swap share` lets a coding tool use my own brain. I still answer, and only stop reading ahead for myself, which threw out what the box had read of your code. And a model that fits beside my brain goes in beside it.
- **Ask me how to get a coding model onto me, in any words,** and I tell you. I searched the web for that.
- **The check of a lab entry could be given up** when my brain was away for long. It waits now.
- **"Puck version number?" got "I don't know my version number" now and then,** and "do I need a coat for the cycle home" a web search. The first is a question I always know the answer to, and the second gets my own forecast.
- **"Stop." with a run on your cycler got bad advice.** I told you to say "stop the SimpliAmp", which I don't do by voice. Now I say where it is done: in its tab, or on its own screen.

---

## [1.45.1] — 2026-12-31

Rain is told in the hour it falls in; I was an hour late with it. Where my model would have you pour water into acid, you hear the right way round. And asking how one of your machines is doing reaches the machine in many more wordings, out loud too.

### Changes

- **I told you about rain an hour late.** The forecast stamps its chance of rain, and whether it is snow, with the end of the hour, and I took that for the start: rain "from about 3 PM" came down at two. Today, tonight, another day and the week, all of them were late by that hour. The last hour of a day counted for the day after it, too. Temperatures were never off.
- **"Does acid go into water or water into acid?" could get "Water into acid, always."** My model knows better, and its first words slipped, out loud as well as typed. Every sentence of it is looked at for that now, and where it has it backwards you hear my own words: "Acid into water, slowly, and never the other way round."
- **"Is the PCR box free?" got a web search, or "Let me check." and then nothing.** Out loud, only the wordings I know reached the machine. Now many more do: "is my PCR done yet", "robot still pipetting?", "prusa stuck again?". And where my model would tell you that it can't see the machine, I look myself. The lid, the block, the bed and the nozzle need no name, as only one of your machines has each of them. For the lid you get its own temperature, which I never told you so far.
- **Asked when to leave for a shop that closes at six, I said when you would be there if you left now.** With 40 minutes to go, that is 5:20 and not 5:25. I count back from the end now, and a question that asks when gets a time, where I could answer "you can leave right now". And my calculator no longer puts its own time in the place of one that your numbers make just as well: when the two are at odds, it is all worked out again.
- **Plain questions about bench work went to the web.** "Can I vortex this?" needs no search, and since I think before I answer, I made one for nearly every third of them. They are answered straight away again. How and why something works, I still look up.
- **"How's the SimpliAmp?", said out loud, got a look through your notes.** My ears write the name as "Simply Amp", two words they know. I take that for the machine now, for a stop too. And asked to stop a run on it by voice, I say where that is done, where I used to say there was nothing to stop.

---

## [1.45.0] — 2026-12-31

You can text me now, on the dashboard's Chat page, and I think before I answer. Ask as loosely as you like: I work out which of my own abilities you mean, instead of searching the web for it.

### Changes

- **I searched the web for what only I can know.** "Hows the pcr machine", typed, got "Searching online": I knew my own requests by their wording, and anything worded otherwise went to a language model that had no way to tell me it was mine. Now it has one. It sees what I can look up or do, and hands a question of that kind back to me in words I take. What only tells you something I answer straight away; what would change something I offer first, and do after your yes; and what a machine would do on your word alone I still only take from you, so I tell you what to say.
- **I work things out before I answer, and the first words still come in about a second.** Where there is a sum, a time or a catch in what you type, my model writes one line of working that you don't see, and then the answer. My own calculator goes over that line. A step that doesn't add up is worked out again from the start, an answer that says something else than it came to is asked for again, and what is still off after that I don't say. A clock read wrong I put right myself: 35 cycles of two and a half minutes from ten past two end at 3:37, whatever the model makes of the dial.
- **A Chat tab in the dashboard.** For when you'd rather not talk, from your phone too: your words and mine in one conversation with what we say out loud, each sentence there as soon as it is written. While you type I read ahead, so that you don't wait for that after you press Send.
- **The same for what you say out loud, when you want it.** "Reason when you talk, too", in the dashboard's Settings. It is off until you switch it on.
- **"What did I ask you first?" and "why does agarose melt?" took two or three seconds to the first word, said out loud too.** For questions about our conversation, and for how and why something works, I began my prompt in another way than usual, and the box had all of it to read again. Now it goes on from what it has read, and the first word comes in under a second. "Did I already ask you to nag me about anything?" gets your reminders, where I used to say no without looking.
- **The weather is mine, however you ask.** "Frost tonight? Seedlings are outside" went to a web search. It is my own forecast that answers now.
- **"For the notebook, the miniprep came out at 312" is a note.** So far it wasn't one, and I could say "Got it" and write nothing down. "Remind me what you're capable of" gets the list, too.
- **"Half a percent" is a strength I can count with.** "Bleach is 5%, and I need 200 mls of half a percent" is 20 milliliters of bleach in 180 of water, from my calculator and not from the model's head.
- **"Is there anything still waiting for my ok?" got a report on my health.** It gets what is waiting for you, however you put it.
- **A missing apostrophe no longer changes what you asked.** "Hows", "whats" and a phone's curly apostrophe are read as what they are, for every machine and every request.
- **Your cycler keeps a record of every run.** Its temperatures, block by block, and where it was in the protocol, every time I look while it runs, and a summary at the end: how far the zones were apart, how hot the lid got, how it ended. They are in `machine-health/runs` in my data folder. Your instrument's serial is masked in them, and `PUCK_RUN_LOG=0` switches them off.

---

## [1.44.0] — 2026-12-30

A lab instrument can now run an operating system of its own, called PuckOS: its screens in Puck's look, drawn on its own touchscreen, and Puck driving it the way it drives a printer. It is open, it is one small program, and you can try it in a browser before it goes near a machine. This first one is built for the SimpliAmp thermal cycler, and it hasn't been on an instrument yet.

### Changes

- **A new kind of machine to enrol: one that runs PuckOS.** PuckOS (in `puckos/`) is an instrument's own program -- its touchscreen, its run, its safety guard -- written once and the same for the instrument, a browser and a bridge board. Puck reaches it over a line of its own, with a key the instrument shows on its screen; then "how's the cycler?", "run colony PCR on the cycler", "pause it", "stop it" and the rest work as they do for any machine, by voice, on the watch and on the dashboard, where it gets a tab in Puck's look. The instrument itself says what it is and what may be asked of it, so Puck needs to know nothing about it in advance.
- **Starting a protocol on it is held to the same rule as starting a print.** It needs the start scope, your own watch, the instrument's own question ("Is the plate in, and the lid closed?") and a clear yes to exactly that, within 90 seconds, and only while it is still the protocol that was described. Stopping a run, skipping a step and carrying on after a power cut are each asked about first, since none can be taken back. A run that was stopped at the instrument is never announced as finished, and its runs are watched and buzzed to your wrist the way a printer's are.
- **Two ways it drives a block, and neither is new firmware yet.** Through the controller an instrument came with -- for the SimpliAmp, by writing the protocol in that controller's own language and never anything that writes firmware, settings or files -- or, later, by PuckOS's own run engine, which is built and tested against a reckoned block but has not heated a real one. Nothing has run on an instrument; the way onto one, a rung at a time, is in [puckos/README.md](../puckos/README.md) and [MAKE-IT-YOURS.md](../MAKE-IT-YOURS.md).
- **Nothing about your running Puck changed.** This release adds PuckOS and the driver for it; your machines, your watch and the dashboard work exactly as before.

---

## [1.43.3] — 2026-12-29

A new guide in the repository, *Make it yours*, on how an instrument whose maker has stopped supporting it can come fully under your own control, with a small bridge board and a capable model. This release adds the document and changes no code.

### Changes

- **New guide: [MAKE-IT-YOURS.md](../MAKE-IT-YOURS.md).** Why and how to reclaim an orphaned lab instrument: the ESP32-P4-bridge-and-model architecture, an eight-step method from "watch, touch nothing" to running software you wrote, and plain safety, legal, and "what we don't publish" sections, with the SimpliAmp as the worked example. Documentation only; nothing about how Puck runs has changed.

---

## [1.43.2] — 2026-12-29

The first time I spoke to your real cycler it showed me something the stand-in machine couldn't: at rest it leaves a step counter sitting at 1, and I'd been reading that as a run in progress -- so I'd never have buzzed your watch when a run finished, and I'd have refused to switch an idle machine off. Now rest reads as rest.

### Changes

- **An idle cycler was being read as one with a run going.** Your SimpliAmp leaves its step counter parked at 1 when nothing is running -- every other field blank, the operation idle, no time left. I'd been treating any step number as a sign of a run, so on the real instrument an idle machine looked permanently busy: I'd have refused to switch its block off or start a preheat ("a run is already going"), held the self-tests back, and -- the one that matters most -- never buzzed your watch when a run finished, because a finished run settles right back into that same resting state. I now read a run only from the fields that truly mark one -- its mode, stage, cycle and title -- so an idle machine reads as idle. Caught the first time I spoke to the instrument itself, not a stand-in.

---

## [1.43.1] — 2026-12-29

An adversarial hardening pass on how I drive your PCR cycler: I turn away a protocol that can't be meant, nothing the machine hands back to me can become a command I didn't choose, and a finished run reads by the name you gave it.

### Changes

- **A protocol that makes no sense is refused in words, not sent.** A stage set to run zero times (`95x0/30s`), one with more than 200 cycles, or one with more than 100 steps now gets a plain "that doesn't make sense" before anything reaches the instrument -- instead of being compiled into a run the machine would choke on.
- **Nothing the cycler reflects back can turn into a command I didn't mean.** The one piece of text it hands me -- a run's own title -- is scrubbed before I send it, and no command's arguments may carry a line break or a tag. So even an instrument answering strangely can't make me send anything outside my fixed allow-list; a test now tries exactly that and checks it's refused.
- **I read the cycler's run state more carefully.** I now treat a broader set of its "idle" and "finished" words as not-running (its own greeting says "READy"), so an idle or finished machine is never mistaken for one with a run going -- and the safeguards that hold me back mid-run never fire when nothing is running.
- **A finished run reads by the name you gave it.** When your watch says a run is done it now says "colony PCR 3," not "colony_PCR_3": the underscores the machine keeps in place of the spaces you type are read back as spaces, the way a print's name already is.
- **Your instrument's serial stays out of my maintenance records even when it has letters in it.** I keep it as I would a password; I now mask it wherever it sits in the cycler's hostname or OS-build string, not only when it's a long run of digits.

---

## [1.43.0] — 2026-12-29

A PCR run finishes hours after you start it. Now your watch buzzes the moment it's done, so you can walk away from the cycler the way you already can from a print.

### Changes

- **Your watch tells you when a run is done.** The thermal cycler is now watched in the background the same way the printers are:
  when a run you started -- here or at its own screen -- finishes, your watch buzzes and says so ("finished the run colony-PCR-3"),
  over whatever it was doing, and a conversation open on your wrist hears it at once. A run going keeps me looking in every twenty
  seconds; nothing is watched while you're away from home, and the one switch that silences the printer alerts silences this too.
- **A stop you asked for isn't dressed up as a finish.** If you abort a run on its tab, your watch isn't buzzed "finished" a moment
  later. And if I lose the cycler mid-run, you hear "I can't reach it, and it was running colony-PCR-3," not a false all-clear. A
  preheat holding the block is never mistaken for a run, so a hold ending is never announced.
- **I still never flash it.** The cycler's own help confirms it will, at a high enough login, flash a board's firmware, write its
  filesystem, reboot it or run its upgrade. I do none of these, by construction: a test now names each one and checks my allow-list
  turns it away before a single byte is sent.

I've hardened how I drive your PCR cycler. A preheat is now all-or-nothing, I never leave the heated lid on without saying so, and I won't touch the block in the seconds just after a run starts.

### Changes

- **The heated lid can't be left on quietly any more.** If a preheat only half takes -- the lid warms but the block doesn't, or the
  link drops between the two commands -- I switch both back off rather than leave the lid climbing toward 105 °C on its own. And
  whenever the lid is on with the block off and nothing running, I say so, on the cycler's tab and out loud, instead of calling it
  "idle." If I truly can't tell (the connection went away mid-act), I say that too, rather than guess.
- **I won't switch the block off in the moment just after a run starts.** The cycler's "what are you doing" answer lags a few seconds
  behind an action, so I now read a second signal -- how far the run is -- as well. If either says a run is going, I leave the block
  alone and won't start a second run over the first. Switching it off also tries both the block and the lid now, and tells you if one
  didn't take, instead of stopping at the first.
- **Running diagnostics no longer freezes the cycler's own touchscreen.** I read them at the lowest access level that can still see
  everything, which doesn't lock its screen, and I won't run the self-tests while a run is going -- they borrow the boards for a
  moment. A self-test now says it "reported no fault" rather than claiming a pass, which is what the machine actually tells me.
- **Tighter under the hood.** I can only ever read a fixed list of its diagnostic values -- never its serial, its secret or its
  Wi-Fi settings; a cycler that stops answering can't hold my connection open; and its maintenance log is written so a power cut
  can't truncate it, with the instrument's serial fully masked.

## [1.42.0] — 2026-12-29

You have a new machine I can run: your SimpliAmp PCR cycler. Ask how a run is going, preheat it, start a protocol, stop one, and check its health. And a new program for my sticks now reaches every one of them by itself.

### Changes

- **Your SimpliAmp thermal cycler is one of my machines now.** It stands on a Puck stick plugged into its Ethernet. Ask me how the
  cycler is and I'll tell you what it's running, how far along, how much time is left and how warm the block is. From its tab you can
  preheat the block and hold it (the "soak forever" first step), start a protocol, continue a hold, or stop a run; out loud you can
  check on it, preheat it, or switch its heating off. A run, once started, is the machine's own: it goes on through a dropped Wi-Fi or
  a restart of mine, and I read how it stands afresh rather than trusting what I last saw. I only ever send it a fixed set of commands,
  nothing that writes its settings, calibration or power, and I never hold control of it longer than the one thing I'm doing.
- **I can speak to a machine that only talks encrypted.** Some instruments answer only over an encrypted connection; I now do that
  (down to the old protocols a bench instrument may use), through a stick or straight from my box.
- **A full diagnostic and the built-in self-tests, kept as a maintenance record.** Ask me to run diagnostics on the cycler and I read
  every board's firmware, serial and lifespan, its voltage rails, thermoelectric current, fault counts, every sensor and driver, and
  tell you whether it looks healthy. "Self-test the cycler" runs its own voltage, sensor, fault, memory and temperature checks on
  each board, without heating anything. Each is written to a maintenance history, so wear and drift can be seen over time.
- **Every stick had to be updated while you waited, and one that was switched off was left out.** `tools/puck-stick update --all` is
  all there is to do now. I keep the newest program for every type of board you have, and each stick gets its own from me as soon as
  it's there and nobody needs its machine. They go one at a time, and if one hands it back, the others don't get it. `tools/puck-stick
  net` says what each runs and what's still coming to it.
- **A new stick took a command for each step, and a repeated name pushed the other one out.** `tools/puck-stick new NAME` does it all
  in one go, and a second stick of the same name becomes "NAME-2".
- **A stick could only be one type of board.** Any other board with an ESP32-P4 is one small file more now, and no board takes a
  program built for another.

### Fixes

- **After a power cut your router may give my computer another address, and no stick would find me again** until each was plugged into
  a computer. Now they look for me by name as well.
- **When the power went mid-update, it was up to you to start it again.** The stick came back with the program it had, and now I send
  the new one again by myself. A stick that briefly lost power during its trial is no longer counted as having rejected the program.
- **With the power back for everything at once, a machine on a stick's Ethernet could ask for its address before the stick could give
  one**, and then be out of reach until switched off and on. The stick remembers what was on its cable and is ready at once.
- **A stick could keep a program it had lost its Ethernet machine under** — I only checked its USB. Now it must find both again, or the
  program before comes back. An Ethernet socket that had crashed its stick twice stayed off until turned on by hand; now it's tried
  again after an hour.
- **Approving one of my own fixes on your watch took me most of a minute, and I restarted for it.** A yes now takes effect in a few
  seconds without a restart, and the other fixes stay on your watch to decide at once.

## [1.41.0] — 2026-12-27

When you tap me, I'm listening sooner: your watch has already found me by then. The watch app for that, 1.13.0, comes to your watch by itself.

### Changes

- **From your tap until Puck was there took up to a second and a half, most of it spent on finding Puck.** Your watch does that part
  now as you raise your wrist, so that only the last step is left when you tap. On a virtual watch, with a link as slow as your
  phone's, Puck was there 0.2 seconds after the tap instead of 0.6 to 0.7. It works on Puck's own screen too, for the next question.
  (As you raise your wrist it takes Puck's tile among your tiles; it needn't be the first. And on a Wi-Fi where Puck hasn't answered
  your watch yet, as yours at home right after this update, the first tap is as before.)
- **What that costs.** As you raise your wrist, about once a minute at most, your watch connects to Puck for a moment. Nobody hears
  you before you tap. It doesn't do it while it is locked or Battery Saver is on. And after 200 times without a tap, which is a day
  or so, it stops until you talk to Puck again.

### Fixes

- **A tap in the very moment Puck restarted, and nothing for up to ten seconds.** The watch waited for a Puck that had just said it was
  going. Now it says at once that Puck is restarting.
- **"Lost the connection", a few seconds into a conversation.** That could happen if the connection hung for a moment as you tapped, and
  you stopped me and tapped again: what the first tap had sent reached me late, and I took it for yet another conversation. Now your
  watch numbers its tries, and I turn away one that comes in behind a later one.

## [1.40.1] — 2026-12-26

When your phone comes back within reach just after you tapped, I now take its connection. The watch app for that, 1.12.1, comes to your watch by itself.

### Fixes

- **"No Wi-Fi, and no phone nearby," though your phone was just coming back.** Puck had looked for it only once, as you tapped,
  and then waited eight seconds for the Wi-Fi alone. Now it waits for both, and takes the first one that comes.
- **A tap just as Puck went quiet, and nothing on the screen.** In that very moment Puck put itself to rest over your tap: it
  listened, and the screen didn't show it. A moment of a few thousandths of a second, but a microphone that is on has to show.
- **"Device memory is nearly full," over and over, while Puck's tests ran on your computer.** Nothing was full. A few of these tests
  go over a small limit on purpose, and the desktop took each of them for a real shortage, three times over. It hears nothing of them
  any more. When a program of yours is stopped because the whole computer has run out, it still says so.

## [1.40.0] — 2026-12-26

From now on your watch app puts its own updates in, first thing when you wake me. This once it still has to come from your computer: version 1.12.0.

### New features

- **Your watch app updates itself, and you don't need a computer for it any more.** Each time you wake Puck it first looks for a new
  one. The watch says "Updating to 1.12.1", and Puck is back a few seconds later. If you had tapped to talk, it is listening again.
- **If you need Puck right then, just talk.** You are answered first, and the update waits until you leave Puck alone. "Not now"
  does the same, tapped or said. "Not tonight" puts it off until the morning, and "Skip the update until Monday" until then.
- **"Update yourself" puts it in at once.** "Any updates?" says whether one is waiting and when it goes in, or why the last
  try didn't work. "Download latest" is enough then. Until now Puck said that it couldn't download updates.
- **It waits for a good moment.** Puck is gone for a few seconds then, and your red button with it. So it doesn't go in in the middle
  of an answer, a lab note or a protocol, nor while a timer rings or is about to, nor while Jacques is moving. In blackout mode it
  waits until the screen is dark. Press the red button in the very last moment, and the machines are still stopped.
- **A slow or broken connection doesn't hold you up.** The download goes on later, from where it stopped. And if a new version
  ever couldn't start, the watch would put in the next one all by itself.

### Changes

- **The watch app is made for Android 17 now.** Until now it told your watch that it was made for Android 14. Android 17 asks
  whether Puck may connect to "nearby devices": that is your home network. Say yes, or Puck goes the long way round, over the
  internet.
- **A timer that goes off now covers the whole screen, whatever app is open,** as the watch's own timers do. Until now it was only a
  small notice there. During a call it still is.

### Fixes

- **A timer without a name was "10 minute done" on the watch.** It says "10 minutes done" now.

## [1.39.0] — 2026-12-26

One touch has all of your machines stand still, and they can go on afterwards. For the red button, install the watch app 1.11.0.

### New features

- **A red button stops your machines at once.** It is on Puck's tile, on Puck's screens on the watch, and at the top of the
  dashboard. "Freeze!", "Stop everything!" and "Stop Jacques!" do the same, while you are still talking. Nothing is
  announced first. You see how each machine is doing, and it counts as standing still only once it says so itself.
- **A machine that Puck can't reach is named, so that you can stop it by hand.** Puck keeps trying for an hour. When the machine
  is back and still running, Puck pauses it and tells you.
- **Pressed by accident, nothing is lost.** Hold Resume down, or say "Resume" and then yes, and what was paused goes on: only
  that, and not a print that was paused before. Kill, held down as well, ends the jobs for good. Tap a machine first, and
  they are for that one. A machine that you had to stop by hand goes on only when you name it.
- **It isn't the power switch.** Puck asks each machine's own software to stop. Jacques ends the move it is in first, and the
  Prusa the moves it has already planned. For a fire, or a hand that is caught, pull the plug.
- **Puck can let a print go on that it paused for you.** After "Pause the Prusa", say "Resume the Prusa". Until now you had to
  walk to the printer for that.

### Changes

- **"Stop all the machines" now stops them.** It used to keep Puck from doing anything on them, and they ran on. "Stand down"
  still does that.
- **"Stop the print" pauses it at once, and so does "Cancel the print".** After "cancel", Puck asks whether to end it for good.
  Until now it could only pause a print, and said so first.
- **One calm "Stop" is still for Puck itself.** If a machine is running then, Puck tells you that "freeze" stops it.

### Fixes

- **On the watch the round edge cut off the beginning of a long question.** The words keep clear of it now.
- **You approved a fix, talked on, and Puck hung up in the middle of it.** It had let your watch back in while it was already
  restarting, and the restart took 41 seconds. Now nobody gets in then. The watch says "Puck is restarting: tap again in a
  moment" instead of "Lost the connection".
- **After every restart, nothing worked until Puck's voice was loaded.** The red button, the dashboard and your alerts are back
  within a few seconds now. Only talking still waits for the voice, a quarter of a minute.
- **After "Restart Puck", the dashboard's settings could say that speech isn't loaded, and stay like that.** They look again
  by themselves now, until Puck and its voice are back.
- **"What is a pulse?" was answered with your own heart rate.** Puck had drafted a fix by itself for "How fast is my heart
  beating?", and it took too much. Now only what is about yours is answered with yours, and Puck turns such a draft down.

## [1.38.2] — 2026-12-25

When Puck needs to know something before it can draft a skill you wished for, it asks you, and you can just answer.

### Fixes

- **Puck had a question about your wish, and never asked it.** At night it tries to draft a skill for each wish, and
  sometimes it needs to know something first. It wrote the question into the wish list and left it there. Asked "What's
  waiting for me?", it said that nothing was. Now it asks you once, after an answer the next day, and again whenever you
  ask what is waiting or what is on your wish list. It also tells you when a wish can't become a skill.
- **Answering that question put a second wish on the list, and the first went on asking.** Puck told you to make the wish
  again with the answer in it, and then knew it again only in exactly the same words. Now you just answer. What you say goes
  under the wish, and the next night's draft goes by it. "What?" has the question said again, "Never mind" leaves it for
  another time, and "Forget that wish" takes the wish off the list.
- **Two fixes stood on the dashboard as set aside, though Puck had learned both by then.** It says so now, and Puck no
  longer looks at them again each time it starts.

## [1.38.1] — 2026-12-25

A fix Puck drafts to its own code is offered only while it can really go in, and several from one night can all go in.

### Fixes

- **Puck said two fixes were waiting for you, and then turned down your yes to both.** A fix goes in only onto the code
  it was tested with, and newer versions of Puck had been installed since the night those were drafted. Puck asked itself
  that only after the yes. Now it looks before it offers: a fix that its code has changed under isn't announced and
  isn't on the watch. Half a minute after Puck has started with new code it runs its tests on it again, as soon as nobody
  is talking, and offers it once they pass. Until now that waited for the next night, and by then there was often a newer
  version again.
- **Of two fixes offered together, only one could ever go in.** The first one changes the very file the second was tested
  with. After a yes to one of them, Puck says that the other comes back to your watch once it has passed with this one
  in, sees to that by itself, and tells you when it's there.
- **Asked what was waiting for you, Puck sent you to the watch for a fix you couldn't approve.** It says now when one has
  to pass the tests again first. The bug list and the dashboard say so too.
- **A fix that was tested again no longer mentioned the other ways to say it that it covers.** They were still in it.

### New features

- **Puck understands "What can you help me with?" and "Faster, please".** Those are the two fixes from that night, and
  they are in now. The first does what "What can you do?" does. The second makes Puck talk faster, and so do "hurry up"
  and "speed up".

## [1.38.0] — 2026-12-25

What a register keeps is now your words, letter for letter; both registers are a tab on the dashboard; and you can take one thing out by saying so.

### At the bench

- **A quote in a register is stored exactly as you wrote it.** Puck has always checked that a line it keeps really
  stands in your entry, ignoring case and punctuation — a model varies both freely. But it then stored the *model's*
  spelling, so an entry that said 5 mM could end up in the register as "5 mm", which is millimetres, and 50 µL as
  "50 uL". The run is now looked up in the entry itself and kept in your characters. Where it cannot be pointed back
  at — a number Puck had already tidied, or a run you wrote two different ways in one entry — the old behaviour
  stands rather than a guess.
- **Both registers are on the dashboard, in a Bench tab.** Every culture with what it is on, when you last moved it
  on and everything you have said about it; every medium batch by batch, with what each was set with. One button
  takes a thing out. As on the watch, Puck says how long it has been and never that something is overdue.
- **"Forget the mint callus."** Taking one culture or one medium out of its register by voice. It only ever names
  something really in the register, it says what is about to go with it — "and the 3 things you said about it" —
  and it waits for a yes. "Okay" is not a yes for this one.

### Fixes

- **Two handlers could answer the same web address, with no complaint anywhere.** The Nightly tab's benchmark and a
  new register page both answered `/api/v1/bench`; the tab read a register where it wanted its runs and showed an
  error. A second handler on the same address is now refused outright when Puck starts.

## [1.37.2] — 2026-12-25

Two ways a register could write down the wrong thing, shut before they did.

### Fixes

- **"A week last Tuesday" was written down as last Tuesday**, seven days out — and that is the one number "what needs moving on?" is read off, so a plate would have been called a week fresher than it is. "A week ago last Tuesday" was worse: it landed on a Friday. A week named before a weekday now counts back from that weekday, not from the day of the entry. A week that names no day at all — "the week before last" — still gives no day, because it is not one.
- **A quote carrying a micro sign could be read as a thousand times itself.** "50 µL of nystatin" was compared with your entry as "50 L of nystatin": the sign was thrown away with the punctuation, so an amount a millionfold out counted as your own words, and the "50 uL" that is really written in its place matched nothing at all. The sign now counts as that "u", as it already did everywhere else Puck weighs and converts.

## [1.37.1] — 2026-12-25

A culture's name begins a sentence again.

### Fixes

- **A culture read out in a list began with a small letter**, spoken and on the watch's screen: "what needs moving on?" answered "mint callus, moved on 21 days ago."

## [1.37.0] — 2026-12-25

Puck keeps track of what is growing, remembers the media you make, and can add to a note you have already saved.

### At the bench

- **What is growing on your bench is a thing Puck can be asked about.** Every plate, callus line, flask and lot of
  seed you speak of in a lab entry goes into a register of its own: what it is, what it is sitting on, the day you
  last moved it on, and what you said about it, in your own words. So "how's the mint callus?" is answered with
  "on MS with BAP, moved on 19 days ago", and what you said about it the last time you looked. Puck never
  says how a culture is *doing* — that is yours to say; it reads your own words back with the date you said them.
  Until now a bench evening's entry became a line a day in Puck's memory, and nothing could be asked of it.
- **"What needs moving on?"** names what has sat longest since you last moved it on, three weeks or more first.
  Puck does not call anything overdue: only you know the interval for a line, so it says how long it has been.
- **It never guesses which plate you mean.** Where the words fit more than one — three plates of the same callus
  line, told apart in the telling by "the one from the 29th" — Puck names them and asks. A note read back off the
  wrong plate would be a lie about an experiment.
- **The media you make are remembered as whole recipes.** What you called it, the volume, the pH and what went in,
  batch by batch, so "what's in my wash buffer?" and "how do I make the rooting mix?" are answered from the last time you
  made it. A single thing Puck says by itself: where a medium was set with something other than the last batch of it
  was, a line goes on top of that entry saying so — the mistake you caught a week late when a plate came out hard
  with agar in place of gelrite.
- **"Add to the note that the second flask was cloudy too."** Puck used to answer that it couldn't edit notes, only save
  new ones, and the thought was lost. Now it goes onto the note you just saved; where something has been written
  under that one since, it is saved as its own note saying which it belongs to.
- Both registers are plain markdown beside your lab notebook — `cultures.md` and `recipes.md` — and they are yours:
  change or take out any line, and Puck reads it as it stands from the next question.

## [1.36.0] — 2026-12-25

Puck knows the hormones on your shelf, converts units itself, and stands by what it worked out.

### Getting it right

- **The growth regulators are in Puck's chemistry table.** Every question about 2,4-D, BAP, kinetin, TDZ, NAA, IAA,
  IBA, zeatin, GA3, picloram, dicamba, abscisic acid, 2iP, cefotaxime or Basta used to end in "What's the molecular
  weight? It's on the bottle." Now Puck weighs them straight away, and says which molar mass it used. Each one's
  formula weight is checked against the periodic table it already carries.
- **A reagent with a number in its name no longer stops the maths.** "How much 2,4-D for 500 millilitres of 5
  micromolar?" went to the model, which can't do lab maths; "two four D" was weighed. Both are weighed now.
- **What something is dissolved in is not what you weigh.** "How much kinetin for 10 millilitres of 10 millimolar in
  sodium hydroxide?" asked back which of the two reagents you meant. The hormone is weighed; the drop of base is
  where it goes, and its own strength ("in 1 molar potassium hydroxide") is the vehicle's, not a stock of yours to
  dilute. Two reagents in a list are still two, and Puck still asks which you mean.
- **Puck converts units itself, exactly.** "What's 5 parts per million in milligrams per litre?" was looked up online,
  and the model's own answer for it was wrong. Puck now answers that, and molar to millimolar, millilitres to
  microlitres, Celsius to Fahrenheit, base pairs to kilobases and the rest, from the definitions. Between molar and
  milligrams per litre it uses the molar mass you gave or the table's, and asks for one rather than guess — by name,
  where it is the form that is in doubt: "Which magnesium chloride is it: hexahydrate or anhydrous?"
- **"And in micromolar for 2,4-D?"**, right after a conversion, is the same amount again in the unit you now ask
  for. It used to reach a calculator, which asked for a mass and a volume nobody had mentioned.
- **"Double check that." stands by the answer.** Asked to go over a sum it had worked out exactly, Puck said "I made
  a mistake" and then answered a different question. Now it says the same answer, and where it came from.
- **"Go on." no longer answers something else.** After "There's more. Say go on", a bare "go on" was treated as a
  question of its own, searched in your notebook, and answered with an unrelated entry from a past day.
- **A question about ranges is a question about numbers.** "What are the ranges of TDZ, 2,4-D, BAP and NAA?" was
  answered "It depends on the species" with no number at all and nothing to say where one might be found.
- **Asking how loud it is, in decibels.** "Can you read the decibel level in here?" and "How many decibels am I at?"
  went to the model, which says it has no microphone. So did "How loud's my voice?", for the shortened "is".
- **"Turn off the lights."** is offered as the flashlight when Puck has switched no machine's light.
- **"How's the battery?", "Is it raining?", "How's the signal?"** went to the model, which has no battery meter and
  no weather, because none of them says "your". A question about somebody else's battery, or a gel outside the
  fridge, still isn't Puck's to answer.
- **"What's the range?" was never a question about numbers** at all: the "'s" was eating the space the rule needed,
  so only "what range" counted.
- Where a search turns up a word that sounds like the one you said, Puck says that word and asks whether it is the
  one you meant.

---

## [1.35.0] — 2026-12-25

Puck can whisper, and you can whisper to it. Say "whisper mode", and "normal voice" to end it.

### Whispering

- **Whisper mode, for where you have to be quiet.** Asked to whisper, Puck only turned its volume down. Now it really
  whispers, in the voice it has and far softer, until you say "normal voice". "Louder" makes it a louder whisper. It stays
  on until you end it, and says so if you may have forgotten.
- **It hears you when you whisper.** Of a whisper it caught the loudest word, or nothing. Now it catches eight out of ten
  from beginning to end. If it doesn't notice that you've finished, or others are talking, tap the watch.
- **On the watch, a whisper gets a whisper back,** also with whisper mode off. If you don't want that, say "don't whisper back".

---

## [1.34.0] — 2026-12-24

Puck has a bug list: say what went wrong, and it looks at each one overnight. On a night with nothing to fix, it practises.

### When something goes wrong

- **Puck keeps a list of what goes wrong with it.** A bug report, said out loud, only got an answer from the language model,
  and nothing was kept. Now "report a bug: the timer read out the wrong name" puts it on a list of its own,
  apart from your notes. Right after it happened, "that was a bug" is enough, and Puck asks what it should have done. Ask
  "What's on the bug list?" to hear them, with what became of each.
- **Every night it tries to fix what you reported.** Where it took your words for the wrong thing, it drafts a fix that waits
  for your yes on the watch, like the others. For the rest, a slow answer or a wrong one, it writes down what it could
  measure, and tells you in the morning that it can't fix that one itself.
- **On a night with nothing to fix, it practises.** Ask for something in words Puck hasn't met, and it takes several seconds,
  or doesn't do it. Now it goes through what you ask for most, tries other ways to say it, and drafts a fix for those it
  misses.
- **A fix can teach it any command now.** Another way to ask for the weather, or for one of your machines, couldn't be learned.

### Sooner

- **What Puck often begins an answer with is ready after a restart.** Each restart forgot the sentences it had voiced, so one
  answer in six waited a third of a second for one it had said on another day. Now it voices those again while nobody talks.
- **The nightly report holds this week's waits against last week's,** and says so when something got slower.

### Your words

- **What Puck had voiced goes with a deletion.** The last hundred or so sentences it said were still in its memory, though not
  on the disk, after you had deleted the exchange for good, until the next restart.

### Dashboard

- **The bug list is on the page of Puck's own,** to add to, tick off and take from. An exchange you flag goes on it too.

---

## [1.33.0] — 2026-12-24

The watch gets through to Puck in about a second after a tap, also when its Wi-Fi was asleep. The watch app is 1.10.0.

### The watch

- **No more long galaxy before the first answer.** After a while without a question, the first one could sit in the swirling
  galaxy for six seconds or more. While your phone is near, the watch keeps its Wi-Fi asleep; Puck woke it and gave it up to
  five seconds before it tried your phone's connection, which had been there all along. Now the phone's connection goes first
  while Wi-Fi sleeps, and Wi-Fi when it is up. It also takes one secure connection to get through instead of two.
- **The first question of a conversation doesn't wait for the model to read.** Before it can answer, the box reads some 1,500
  words of instructions. It keeps only what it read last, so more than half of all conversations began with two seconds of
  that. Now it reads them again while nobody is talking.
- **The nightly report says how long the watch took to get through,** the usual time and the longest, and over what.

---

## [1.32.0] — 2026-12-24

Puck looks your lab entries over: it asks about a number that doesn't fit, reminds you of what you'll do later, puts a
short version above your own words, and learns from what you answer. The watch app is 1.9.0.

### Lab entries

- **Puck checks the numbers of a lab entry, and asks about one that doesn't fit.** A wrong one went into the notebook, and
  from there into Puck's memory. Now it does the sums once an entry is saved: "3.26 grams per liter in 1 liter is 3.26
  grams, but you weighed 4.26. Did you mean 4.26 grams per liter?" Your answer puts it right, in the entry and in what Puck
  remembers from it, or leaves it, or marks it as something to check. "Change it back" takes that back. It looks at weights,
  at dilutions from a stock, and at the pH. An entry that adds up gets no question.
- **Puck keeps reminders for another day.** "Remind me on Friday to order agar" only got "In how long?" It can be a day, a
  time of day, or both, and Puck says when it will remind you. It tells you on the watch, or in the conversation that is
  open. "What are my reminders?", "make it ten", "cancel the reminder about the agar".
- **Puck learns from what you answer.** How strong you make things, what is right though it doesn't look it, and your hour for
  reminders. When its questions are mostly for nothing, it stops asking them. It is all in one file of your notebook,
  usual.md, to read and to change. Ask "What have you learned from me?"
- **What you'll do later is offered as a reminder.** "I'll check the plates in three days", in a lab entry, gets "Shall I
  remind you on Sunday at 9 AM to check the plates?"
- **A long entry has a short version on top.** It is marked as Puck's, and your own words stay under it to the letter. A
  number that doesn't stand in the entry never gets in: that line is your own sentence instead. "Summarize my last lab
  entry" reads it out.
- **You can have less of it.** "Stop asking me about my lab entries", "don't write anything on my lab entries", "stop
  checking my lab entries", and "check my lab entries again".

### Dashboard

- **Puck's lines in the notebook stand apart from yours.** They can be taken off, and changing an entry changes your words
  only.
- **Your reminders are on the To-do page.** What Puck has learned from your entries is on the Memory page. Both can be taken
  out there, and a reminder set.

### Nightly report

- **It counts how Puck's answers went over.** How often you had to correct it, ask again or cut it off, against the week
  before, and what became of its own questions. So it shows, week by week, whether Puck gets better.

### Watch app

- **A reminder is called one.** It feels softer than a printer's alarm, and on a locked watch its words are neither shown nor
  said.

### Fixes

- **"Update." got "I don't know what you'd like updated."** Puck says now whether there is a new version, for the watch too,
  and how it gets on.
- **`tools/watch-install --wait` waited in silence for a watch that had forgotten the computer.** It says now that the watch
  has to be paired again.
- **"10 grams per liter, 5 grams of it" was read as 5 grams per liter.** The sums went wrong with it.
- **Asked about last week, Puck was shown only the beginning of a long entry.** Where there is little room it reads the short
  version, which has all of it.

## [1.31.4] — 2026-12-24

"Go on" reads all the rest.

### Fixes

- **Of a long lab entry read back, "go on" read only the next part, though Puck had said it would read the rest.** An entry of
  a minute took three of them. It reads all of it now, and stops to ask only after some two or three minutes.
- **"Which machines are online?" said "I can't reach the Prusa and the NanoDrop".** It says "or" now.

## [1.31.3] — 2026-12-24

What Puck's own logs of three days showed going wrong at the bench.

### Fixes

- **"Turn up your volume to 50%" got "Did you mean: louder?"** Only "turn your volume up to 50%" was understood. Either order
  works now, up or down, to an amount or by one, or all the way. Right after the volume, so do "turn it up to 50%", "a bit
  more" and "40 percent".
- **"Any new updates for you to download?" was looked for on the web**, which has the release notes of other assistants. Puck
  says which version it is, which one the watch app is, and whether a newer watch app is out. And whatever the question was, a
  search for a "Puck assistant" isn't made any more: Puck answers from what it knows about itself.
- **A long lab entry was read back up to the middle of a sentence, with every "um", and there was no way to hear the rest.**
  It is read in whole sentences, and "go on" reads the rest. The "um"s stay in the notebook and aren't read out.
- **The voice said "friable" as "fri-uh-BLEH".** It says that and sixteen other lab words right now, among them Murashige,
  trichome, cytokinin, meropenem and homozygous.
- **Told "Continue, you were cut off", Puck went on with an older answer.** It says its last one again.
- **"What about now?", right after asking how loud your voice is, was answered with a printer.** It takes the same reading
  once more, for anything Puck reads: a sensor, the battery, a machine.
- **"Which machines are online?" got "I can't see your systems".** Puck asks each of them, and says who answers and who
  doesn't.
- **"Find a paper that focuses on root growth" was looked for in just those words.** Puck looks for root growth. And on the
  watch, which can't show a link, it says where the link is instead of "here's the link".
- **Asked why "Hey Puck" doesn't wake the watch, Puck didn't know.** The watch app has no wake word: tap Puck on its screen,
  or its tile. Puck says so now.
- **One in six of the facts Puck learned at night ended in the middle of something.** They may be half as long again, and end
  where a sentence or a part of one does.
- **"What's the version of your operating system?" was searched for on the web**, and "What's the pressure outside?" too: the
  one is Puck's own, and the other is what the watch measures.

## [1.31.2] — 2026-12-24

More ways to ask for a measurement, and an error that was none.

### Fixes

- **"Measure the first sample", "take a reading", "measure the DNA in sample two" and "NanoDrop it" still got a chat.** They
  measure now. "The second sample" is kept as sample 2, as "sample two" is.
- **The night's report counted an error when a watch was cut off while Puck was answering it**, as when Puck is started again
  at that moment. Nothing is lost by that: the watch sends again whatever wasn't confirmed. It is no longer counted.

## [1.31.1] — 2026-12-24

Two things you asked for in plain words yesterday, and Puck didn't do. And its tests take a minute, where they took forty.

### Fixes

- **"Measure sample." got a chat instead of a reading.** Only "measure the sample" was known. "Measure a sample", "the next
  one", "my RNA" and the like now measure as well, and "measure sample two" keeps the reading under that name, in the
  notebook too.
- **"Turn off the lights", right after "turn on the lights on the OT-2", switched nothing.** Puck asked for the flashlight
  instead. The lights are now the ones it switched last, a machine's or its own, for an hour; "turn them off" right after.
  Asked with none switched, it says how to ask for a machine's.
- **At night there was time to try one fix to Puck's own code, and the next one waited a day.** Each is held against all of
  the tests, which took 40 minutes on the box. They take one now.
- **A file changed twice within a few milliseconds could be taken for the older one**, on the Tiiny box, whose clock for
  files goes in steps: a fact taught in the place of another would have stayed as it was. Nobody has seen it happen; the
  tests did, run on the box for once.

### Test fixes

- **The tests took forty minutes on GitHub, and as long again for every release.** `server/tests/run.py` runs all 4,400 in
  about a minute on a laptop, several files at once, each with folders of its own. Waits are skipped where nothing is going
  on, one that fails is tried once more alone, and one that writes into your real notebook is found.
- **Some tests failed on a computer with a lot to do.** What they check no longer depends on how fast it is.

## [1.31.0] — 2026-12-23

The NanoDrop has a tab of its own on Puck's dashboard, with everything it can do. A machine that is driven over Ethernet
can be brought under Puck too, and there is a step-by-step way to bring the next one. The boards need their 1.4.0 for the
Ethernet: `tools/puck-stick update --all`.

### NanoDrop

- **The NanoDrop can be worked from Puck's dashboard.** Blank, measure, check whether it is clean, look with the lamp
  out, press the arm. The spectrum is drawn while it is taken and gets better scan by scan, it can be stopped between
  two of them, and what it is doing is shown whoever asked, by voice or on the page. Agents can do the same through the
  dashboard's API.
- **It measures more than DNA and RNA.** Protein from its absorbance at 280 nanometers (BSA, IgG, lysozyme, or your own
  protein's extinction), the density of a culture at 600, any nucleic acid with a factor of your own, and a whole
  spectrum from 220 to 750 nanometers, read at the wavelengths you name.
- **A sample can have a name.** Typed on the tab before it is measured ("prep 1" goes on to "prep 2" by itself), or given
  to a reading afterwards, one taken by voice too. It goes into the notebook and the list of readings with it.
- **With the arm up, its lamp isn't flashed.** Asked from the tab, the NanoDrop looks for the room's light first, with
  its lamp out. When it sees any, it says so and waits for you.
- **"Stop the NanoDrop" stops it.** So do a tap on the watch and the tab's own Stop: between two scans its lamp is put
  out, the arm let up, and nothing is kept. A tap used to count only until it had begun, and the lamp then flashed to the
  end of a blank you had called off. "Stand down" stops whatever is under way as well.
- **How it is, at a glance.** Whether the lamp is out, about how many flashes it has given in all, how bright it was at
  each blank, how long the blank is still good for, and how far the short path has been measured on your instrument.

### Machine

- **A machine that is driven over Ethernet can be brought under Puck.** On the home network, or with its cable in the
  Ethernet socket of a Puck stick, where nobody else can reach it. The stick finds out what is at the other end, gives a
  machine that stands alone an address, and never gives out addresses on somebody's network. It is off until you turn it
  on: `tools/puck-stick ethernet`.
- **There is a way to follow for the next machine.** `PUCKIFY.md` goes from an instrument on the bench to one Puck
  drives: what to find out before a line of code, a driver to copy, its voice commands, its tab on the dashboard, and
  what to test. A PCR cycler, the SimpliAmp, is filled in as the example, as far as it can be without having one on the
  cable. `tools/puck machines knock` says which ports of a machine answer, and with `--ask` what it says to a question.
- **All the boards together are the Puck net.** "How's the Puck net?" says what is on each, and so do the dashboard and
  `tools/puck-stick net`.

### Fixes

- **With its arm up, the NanoDrop's lamp flashed twenty-five times before Puck said so.** Asked out loud, it stops after
  the first scan now, which is two flashes, and when the arm is lifted in the middle nothing more is flashed. A bright
  lamp beside the instrument doesn't stop it.
- **A drop that broke while it was measured gave a number all the same.** The scans didn't agree, and their average was
  told as if they had: a culture of 2.5 read as 9.5. Puck asks for a fresh drop now.
- **Good samples were flashed twice as often as they needed.** Every one of them measured the instrument's second path
  again, for as long as it would have lasted. After ten of them that is known well enough, and only a sample too strong
  for the first path is read at the second.
- **That the lamp won't go out was the last thing Puck said, if it got to it at all.** It is the first now.
- **A board could restart if its machine was unplugged at the very moment it was being reset.** It takes a look first
  now. The lamp was looked after as it came back, as after any restart.
- **An update of a board could fail for no reason of its own.** When the connection ended just as the update began, all
  three tries were made on the one that had ended.
- **Asked how the NanoDrop is just after a restart, Puck said to ask Puck.** With the board's power off it went on saying
  so. It says that the board isn't connected now.
- **The switch for "Puck may act on your machines" was the wrong way round.** It was off when Puck might, and on when it
  stood down.
- **A library in Puck told Microsoft what kind of computer it runs on.** It is the one that runs Puck's voice and its
  hearing, onnxruntime, and from its version 1.32 on it does that by itself: the processor, the system, a number it gives
  that computer, and it can name the models it loads. Nothing that was said, and nothing you keep. Puck switches that off
  now, before the library is loaded.
- **Running Puck's own tests left hundreds of folders behind each time.** Many computers keep their temporary folder in
  memory, and there that was memory gone until the next restart. The tests clear up after themselves now. And one of them
  made a file in Puck's real data folder where there was none yet, a key for commands on that computer: not any more.

---

## [1.30.0] — 2026-12-23

The NanoDrop ND-1000 works without a laptop beside it, on a small board of its own, and its lamp — which is next to
impossible to replace — is lit for about a fiftieth of the time it used to be.

### The NanoDrop

- **It no longer needs a laptop beside it.** A small board (Waveshare's ESP32-P4-NANO, about 20 dollars) takes the
  laptop's place: the NanoDrop plugs into it, and it reaches Puck over your Wi-Fi. "Blank" and "measure" work as
  before. Making one is two commands and no soldering: `stick/README.md`.
- **Its lamp is lit for a fiftieth of the time it used to be.** It is a xenon flash lamp, and it wears out by being
  lit. Puck now lights it only for the instant of each scan — two flashes, about 24 thousandths of a second — instead
  of leaving it burning through a measurement, and takes a dark scan beside every lit one. A whole blank at both paths
  and a sample costs about four tenths of a second of lamp, where the instrument's own software flashes for seconds.
- **Puck can tell you whether the lamp is out, and keeps count of its life.** Ask how the NanoDrop is and it says
  whether the lamp is lit, how long it has been lit in all and about how many flashes that is. If it is ever lit and
  won't go out, Puck says so out loud and on your watch, and tells you to unplug its power.
- **A measurement no longer knocks the NanoDrop off its USB.** Reading a spectrum while the lamp flashes is what did
  it — four times out of four — and it left the lamp burning until somebody pulled the cable. Nothing is read from it
  now while its lamp may be lit, and the board holds it to that whatever Puck asks.
- **"Is it clean?"** reads the blanking liquid again and says how much of the last sample is still on the pedestal, to
  Thermo's own limit of 0.050 absorbance. It tells you what the trace looks like — nucleic acid, protein, or salt —
  measures its own noise so it won't call a clean pedestal dirty, and knows the difference between something on the
  glass and the lamp having drifted since you blanked.
- **A reading is taken at the path that doesn't have to be assumed.** The 1 mm path is the one the maker calibrates;
  the short one is only as good as the ratio between them, which differs from the nominal figure by about a tenth on
  the instrument this was built against. Until that ratio has been measured here, readings are taken at 1 mm wherever
  they can be, every sample read at both paths now contributes its ratio, and a reading that has to rest on the
  nominal one says so.
- **A cloudy sample is read twice over.** Scattering is not the same at every wavelength, so taking a flat line off a
  lysate or a phage prep leaves it reading high — a sample that is really 100 nanograms per microlitre reads 140.
  Puck now also fits a scattering curve, says both numbers, and says how cloudy the sample is. The strategy is Isaac
  Yonemoto's, from his Elixir driver for this instrument: `THIRD-PARTY.md`.
- **The NanoDrop is sent only the commands it is known to be safe with.** Its kind has others that write to the memory
  its calibration lives in, and nobody could give that back. The board refuses the rest, whatever Puck asks.

### Boards

- **One board for each machine, as many as you like, all updated over Wi-Fi.** A board needs a cable once, to be set
  up. After that, `tools/puck-stick update --all` sends a new version to every board, one after another. A version
  that crashes, hangs or can't reach Puck makes way for the one before it, by itself, and so does one that worked at
  first and then keeps crashing. A board that restarted by itself tells Puck why.
- **A board can be moved to another machine without a cable.** `tools/puck-stick sticks` shows what is plugged into
  each board, and `tools/puck-stick allow` tells a board to work with it.
- **A board no longer drops its connection every forty seconds.** One that had something to say every few seconds was
  never quiet enough for Puck to send it a heartbeat, and gave up waiting for one. It asks for itself now.

### Safety and privacy fixes

- **Another program or login on Puck's own machine could have had your exchanges deleted.** Puck took a token as proof
  that a command came from its own user, and gave that same token to any device that asked for its settings. The proof
  is a secret of its own now, which nobody is given. From another machine it couldn't be done.

---

## [1.29.0] — 2026-12-23

A full review of all of Puck, by reviewers who knew nothing of the reviews before it: about 400 faults, each
reproduced before it was fixed. Needs watch app 1.8.0 for what is said of the watch.

### Lab number fixes

- **A question with two substances in it got one weight, and a pore size or a time of day could become an amount.**
  "How do I make 500 mL of 50 mM Tris and 150 mM NaCl?" gets both weights now, a recipe is no longer taken for a
  dilution, and Bis-Tris is weighed as Bis-Tris. A formula that lost its brackets ("CaOH2") is asked about, and the
  molecular weight used is said with every answer.
- **What a stock goes into was counted twice.** "How much 6X loading dye for 25 microliters of PCR product?" is 5
  microliters, not 4.17. For several bottles or reactions, the answer says that it is for one. What is in your flask
  is no longer taken for the stock, and before an answer like "add 500 liters" Puck asks which volume you meant.
- **"And for a liter?" after a calculation was left to the model.** Now it is that calculation again, for a liter;
  "half of that", "10 percent more" and "and at 100 millimolar?" too, the answer to "What's your stock concentration?"
  goes to the calculator, and "what if I have a 10X stock?" changes the stock, not what is made.
- **A primer's melting temperature, a molecular weight or an antibiotic's strength could be the model's own number.**
  It is worked out, read from your notes or a page, or searched for, and never said from memory. Temperatures, times,
  speeds and enzyme units off a page are held to what the page says.
- **"One-and-a-half hours" was half an hour, "By 1:30" a 30-fold dilution, and a minus sign or a decimal point at the
  front of a number was lost.** A number said with a breath in it is one number in a lab entry.
- **"96. That's the standard plate." was said without the 96.** Numbers that are the answer are said; those of a list
  aren't.
- **What 1 milliliter of 95 percent ethanol weighs was said to be 950 milligrams.** It is 0.804 grams: Puck has the
  table, and uses it for volumes too.

### Notebook and paper fixes

- **Most questions about your own work never reached your notebook.** "When did I infiltrate the benthamiana?", "What
  voltage did I run the gel at?", "Did the digest work?" got "I have no record of that", or a web page's answer. With
  made-up notes, 17 of 17 are answered from the notebook now; it was 2.
- **A number of yours was sometimes the model's guess, or put on the wrong thing, and sometimes a right one was held
  back, even one the notes plainly hold.** What Puck says of your readings is checked against the notes in any unit
  and in lists. Samples that differ only by a number, like plate 3 and plate 4, are told apart, and both amounts in
  "100 mg/L kanamycin and 300 mg/L timentin" are the medium's. A reading of another kind, like an OD of the same
  plant on another day, no longer holds an amount back.
- **"What did I do last week?" was answered from two days of it.** It takes the whole week now, and a note three weeks
  old is found. When your files can't be read, Puck says that, not that the thing isn't there.
- **A paper's "1-2 mg/L" was read out of its PDF as 12, and "10^8" as 108.** Papers read before are read again. Web
  pages that write "100 mg·L~(-1)" or "20~25 mg/L" are read right, too, and so are those that write a raised number
  with signs no font shows: their figures counted as being on no page and were left unsaid. Where the number you
  asked for is the one left out, Puck says so instead of answering around it.
- **"Get me the Mullis 1987 paper" and "send me that paper" got another paper, or none.** Both work, and so does
  "another one". Nobody's study is cited that Puck hasn't read.
- **"Make a note of that" wrote down the words "of that".** It writes what was just said, with your question. A note
  that can't be saved, or is said as the connection drops, is told and written as soon as it can be.
- **"Open the notes from yesterday" started a new lab entry.** It reads them.
- **An old day's entry could be damaged when it was changed.** Pages saved on Windows, in another alphabet, or edited
  by hand keep every character, and "5 µL" on one of them is no longer read out as "5 L".

### Timer and lab entry fixes

- **"5 minutes for the gel and 10 for the PCR" set one timer of 15 minutes.** It sets two. Several things asked for in
  one breath are all done, in order, and what isn't done is said. What you say twice is done once, and what you take
  back in the same breath ("Cross off tips. No, cross off gloves.") isn't done.
- **"No, fifteen" or "cancel that" right after a timer didn't reach it, or reached another one.** They mean the timer
  just set. "My timers" are all of them, and a timer named "wash and stain" can be cancelled by its name.
- **"A 45 second timer for the heat shock at 42 degrees" wasn't set.** It is, and a timer that repeats, or one for a
  time of day, is answered with what Puck can do.
- **"Go to the next step" and "go back one step" didn't move an open protocol.** They do, and "next, put the tubes on
  ice", said to somebody beside you, doesn't. "Say that again, the centrifuge is loud." reads the step again. A
  protocol keeps its place when its file is edited, and a step's timer can be started again.
- **A ringing timer couldn't be snoozed, and rang on through "Stop, I'm coming over".** "Snooze", "Add five minutes"
  and "Can I have five more minutes?" turn it off and set the next one.
- **A lab entry could end when you looked at the watch, or go on through a phone call.** Now the look doesn't matter,
  and the call ends it, as was always meant.

### Printer and machine fixes

- **A print could be called "it didn't start" when it was printing, or nobody could tell.** Only one the printer
  didn't get whole is said not to have started. A print on its way up can be stopped, by "No, stop!" as well, and one
  that was going up when Puck restarted is told of.
- **"Thanks, that's it", said while Puck waited for "Is the bed clear?", would have started the print.** It takes a
  clear yes: "okay" alone starts nothing and deletes nothing, and "Yes, please" is a yes at last.
- **A printer alert could be lost, or said twice, and what you were saying as it came was gone.** It is given until
  the watch has it, once for each stop. What you had just said is done all the same, and after an alert "pause it"
  goes to the printer, in the middle of a lab entry too.
- **What Puck said it was doing on a machine wasn't always done.** It is done, or you are told that it wasn't. "Pause
  the printer" pauses the print; "Is the Prusa broken?" and "Is the box well?" ask that machine.
- **The NanoDrop gave a reading when no light had reached the sample.** It says so instead. A blank too old to measure
  with, a reading that couldn't be written down and an instrument put in another's place are said, too.
- **Qubit files lost their units or their day when a spreadsheet had saved them.** Dates are read one way for the whole
  file now, and dilute samples are no longer shown as 0.0. Readings kept before stay as they are.

### Deletion and privacy fixes

- **Deleting an exchange left parts of it behind.** They were pieces of a dictated entry, a second recording, a
  picture of the screen, or a note not yet saved. All of it goes now, nothing of the exchange beside it does, and Puck
  says what is still in your notebook.
- **A question before something is deleted, tapped away at its first word, still took the next "Yes".** It is asked
  again first, and only a yes to the whole question deletes.
- **What was deleted for good could be written back by the night's work.** It no longer is, and no draft is made from
  it.
- **Deleting one fact could take others with it, unsaid.** They are named first, on the dashboard as well.
- **Words out of your notes, protocols or a private question could end up in a web search.** They stay here in any
  spelling, and a question about your own work is searched for online only when you say so.
- **A spoken look-up went online during a breath in the middle of the sentence.** It waits until you have finished,
  which takes up to 0.6 seconds longer.

### Security fixes

- **A stranger on the same Wi-Fi could end your watch's conversation, or use a token overheard at home.** Each
  conversation has its own token now, and a paired watch works it out itself: nothing that could be passed on is sent.
  A watch that goes back to an older app has to be paired again.
- **A cafe could be taken for home, with a VPN on or with a Wi-Fi that names no router.** Home is known by its router.
  On a network whose router can't be told, set `PUCK_HOME_NET=always` if it is home.
- **A skill turned on by voice could read files and use the network.** It runs shut in now. One that needs more is
  approved on the computer, and a yes turns on exactly the file the night checked.
- **Humming at the watch could stop the whole server for seconds, and a stranger at home could fill its disk.**
  Neither can happen any more, and a lost watch can be unpaired with the disk full.

### Dashboard and watch fixes

- **What you were writing on the dashboard was lost when the page drew itself again.** It stays, also when something
  new comes in.
- **Recordings on the Conversations page didn't play, and what was deleted stayed on the page.** They play, and it
  goes.
- **The Overview said "Puck is well" when it couldn't hear, think or speak.** It says what is wrong.
- **A question asked with the wrist lowered was cut off, and the crown pressed right after the last word threw it
  away.** Both are heard now. A tap gives as long to ask as any other start.
- **"Volume ten" wasn't the loudest, and "turn the volume up two" turned it to two.** Ten is as loud as Puck goes.

### Other fixes

- **"Did you mean...?" was asked about commands heard perfectly, and an offer could go the other way than you asked.**
  "Shut off blackout mode" turns it off.
- **Crossing off, removing or forgetting could take the wrong thing.** When a word of yours doesn't fit, Puck asks
  which one, by name, and listens to the answer: "the second one", or "both".
- **"Please" and "right now" could lose a command, or end up in it.** "Open the miniprep protocol, please" opens it,
  "Take a note, please" no longer writes a note that says "please", and "Is it raining right now?" is the weather
  here. An order may begin and end as people talk: "Also, ...", "Would you mind ...", "..., would you?", "..., thanks
  a lot". With a remark or a reason beside it ("Cancel the gel timer, it's done") it is done, too.
- **With the watch and the desk puck asked at the same time, one could get the other's answer.** Each has its own.
- **"Tonight" ended at midnight, the weather of a town came in Celsius unasked, and in another town Puck kept the last
  one's time for twelve hours.** All three are right now.
- **On a computer without a graphics card, "Sure." could be heard as "Salmonella", and "Stop." as "Streptomycin
  Staphylococcus".** With a lab word in what it heard, Puck now listens to the recording once more without its list of
  them, and the word stays only if it still sounds like that.
- **Puck could begin to talk by itself a second after a tap had quieted it.** The morning's news waits until you ask
  for something.

## [1.28.1] — 2026-12-22

### Fixes

- **"What version of the watch are you running?" was answered with the models Puck uses, and no version.** It now gets
  Puck's version and the watch app's, as "what version are you on?" does.

## [1.28.0] — 2026-12-21

### Fixes

- **A print that had started could be reported as "it didn't start".** It then stayed in the queue to be sent again.
  Now a file the printer took always leaves the queue, and Puck watches it from that moment.
- **"Is the bed clear?" could be answered by a yes that came too late, or never heard.** An offer now counts only once
  its question was heard to the end, lasts 90 seconds, survives the watch reconnecting, and a tap, an alert or a lab
  entry lets it lapse. A yes to an offer that lapsed is told so, never answered by the model.
- **Over the watch's lock screen, a printer alert's conversation answers only the printers.** Anything else is "Unlock
  your watch for that." Nothing else of Puck shows over the lock screen, and the microphone stays off until Puck has
  said the alert. Needs watch app 1.7.5.
- **Printer alerts reach you more reliably.** A slow server no longer stops the watch asking; the watch keeps its pace
  while it sleeps, comes back after a restart or an update, and keeps every alert it hasn't said. A stale one isn't
  said, and an alert said late says how long ago.
- **Deleting for good finds more, and says what it couldn't read.** A draft fix or skill made from the deleted words
  goes too, and a file Puck couldn't read is named, never passed over as gone.
- **A crash in the background no longer writes your words into the system's journal.**
- **The dashboard holds sign-ins tighter.** A new token ends every session, even one signing in at that moment, and
  an agent with an old token no longer locks everyone else out. Live pages catch up after a restart, and drop an
  exchange the moment it is deleted.
- **A Qubit file that quotes its decimal commas is read right.** "0,105" was taken as 105.
- **The watch repeats a sentence cut off when the earbuds drop.** It never did on a real watch: the call that tells it
  was never registered.

## [1.27.0] — 2026-12-21

### New features

- **When a print stops for you, Puck says so on your watch at once, over whatever it is doing.** The printer needs
  you at its screen, has an error, paused, stopped, or Puck can't reach it while it prints: the watch buzzes like an
  alarm, comes up, and Puck says what happened, so you can answer "pause the Prusa". It says when a print finishes
  too. A pause you asked Puck for is no alert. Needs watch app 1.7.0; off in the dashboard's settings.

## [1.26.0] — 2026-12-21

### New features

- **The dashboard has a Voice tab: the voice tuner, served by Puck itself.** Shape a voice by ear in the browser, with
  the very model files Puck speaks with. It starts from Puck's own voices, and "Give it to Puck" keeps the voice and
  speaks with it at once. Nothing on the tab comes from another host.

### Fixes

- **The count of fixes waiting showed on the dashboard's Settings tab.** It belongs on "Puck's own", and now it shows
  there again, goes when none is waiting, and keeps up when one more comes.
- **One of Puck's own tests couldn't even start when the whole suite ran.** The voice tuner's tests run now, with all
  the others.

## [1.25.1] — 2026-12-21

### Fixes

- **"Can you print please?" was asked what to print, though one print was waiting.** Now Puck offers the waiting print,
  and asks whether the bed is clear.
- **"Print what is queued up" searched the web for printer queues in Windows.** Now it means the print that is
  waiting, as do "whatever's queued" and "the one in the queue". "What's queued up?" lists the queue.

## [1.25.0] — 2026-12-21

### New features

- **Puck can start a print on the Prusa, after asking whether the bed is clear.** Put a sliced file in its queue, then
  say "print the P4 case on the Prusa" on your watch. Puck says how long it takes and how much filament, then asks
  "Is the bed clear?", and only your yes starts it. It checks the printer first: idle, the filament it was sliced
  for, the right nozzle.
- **Ask Puck what's waiting to print.** It names each print in the queue, with its time and filament. The dashboard
  lists them too, but a print only starts by voice.

## [1.24.0] — 2026-12-21

### New features

- **The dashboard shows your conversations as they happen.** Each exchange appears the moment Puck hears it: what it
  heard, whether a command, the model or a search answered, what it said, and how long the first word took. Each one
  can play its recording. It shows the same verdicts the nightly review would give.
- **Flag an exchange from the dashboard and it goes in that night's review.** It is listed under "Flagged by you",
  with why if you said. Deleting the exchange deletes its flag too.

## [1.23.0] — 2026-12-21

### New features

- **The dashboard has a Readings page.** Every NanoDrop reading is listed by day. Its spectrum is drawn in Puck's dots,
  and up to four can be laid over each other to compare. Point at a curve for its value; the raw file downloads in one
  click.
- **Qubit readings come in from its USB drive.** Save the Qubit's data to its drive as usual, then pick the file on
  the Readings page. Only readings that aren't there yet are added, and the import goes in your notebook.

## [1.22.0] — 2026-12-21

### New features

- **The NanoDrop reads weak samples five times more finely.** A blank now covers both of its paths. A sample is read
  at 1 mm first, and only a strong one, over about 500 nanograms per microliter, at the short path. The watch's card
  says which.
- **Puck measures the NanoDrop's short path on your own samples.** Anything in range at both paths is read at both,
  and the ratio is kept, so a strong sample doesn't jump where the paths change over. It need not be the nominal 5.

### Bug fixes

- **The first NanoDrop readings were five times too low.** The instrument measured at its short path and Puck worked
  it out at 1 mm, so a reading came out at about a fifth of what it was.

## [1.21.0] — 2026-12-21

### New features

- **Puck runs your NanoDrop.** Say "blank" with the buffer on and the arm down, then "measure" on the sample, or
  "measure RNA". Puck says the concentration and both ratios, shows the number and the spectrum on the watch, writes
  the reading in your notebook, and keeps the whole spectrum. It won't measure without a blank from the last half hour.
- **Machines that only speak USB can reach Puck through a stick.** A small computer beside the machine passes its USB
  to Puck over the network. Until a hardware stick is ready, a laptop can be the stick.

## [1.20.1] — 2026-12-21

### Bug fixes

- **"What's the status on Jacques?" is answered with Jacques' status.** The model said "I can't see Jacques from here",
  and the same for Branzino and the Prusa printer: "the status on" wasn't a way of asking yet, nor a machine's name with
  "printer" after it.
- **"Do you have control of my OpenTrons?" says what Puck can do with it:** check how it is and what it ran last, and
  switch its deck lights, but not start runs. The model had said no.
- **Your machines answer to the names you use:** the resin printer, the Opentrons or the OT2, the Prusa printer or the
  filament printer, as long as you have only one of each kind.
- **"What's the brightness in the room?" reads the watch's light sensor.** It searched the web.

## [1.20.0] — 2026-12-21

### New features

- **"What's new?" says it in plain words, and "what do the updates mean?" explains them.** Puck reads its own release
  notes, never the web: which version and what kind of release, then what changed in a sentence or two, which the box's
  model makes from the notes; ask again, and it goes through the changes one by one. "Summarize the updates" and "what
  do they mean?" are answered from the notes of the last few releases. Asked these, Puck used to search the web and
  find a web editor called Puck, or say it had no update information.
- **A fix waiting for you opens on your watch as Puck says so, and the watch tells you when it is in.** The
  conversation stays open while you read it, and "A fix is waiting" stays at the top of the screen until you decide,
  even after the conversation ends. Approve and Decline each take a second tap at the top now, so a stray tap can't set
  a good fix aside either. After you approve one, Puck restarts to take it in, and the watch checks back quietly and
  shows "The fix is in". The fix's screen is readable too: the cloud makes way, as a ring at the edge. (Watch app
  1.6.22)
- **"What can you do?" is short: four sentences, not twenty-three.** "Everything you can do" gives the whole list, and
  "what can you do, with examples" how to ask for each.
- **"All your voices" names every one,** American and British, women and men.
- **The night's jobs give way when you talk to Puck.** A draft the box was writing overnight stops the moment you open
  Puck, and waits until you're done.

### Bug fixes

- **"Tell me if there's anything waiting for my approval" lists what's waiting.** The model answered it instead, and
  said "nothing is waiting" while a fix was. The model is also told now that it can't see what waits.
- **A "Hey Puck" heard as "APUC" is taken as the call.** Puck answered "I'm Puck, not APUC" instead of the question.
- **"Slow down your voice by 2 percent" does just that, and a voice kept faster says so when you switch to it.** CASE
  came back at 241 percent of its own speed without a word, and it took "talk slower" four times.
- **"Return to normal voice", "calibrate the wrist snap" and "what's your current version?" are understood.** The
  version answer gives Puck's own version as well as the watch app's.
- **The night's memory keeps a fact written with units.** "100 mg/L" was said as "100 milligrams per liter", and a true
  fact was dropped over the "L".
- **The night's fixes learn from what Puck worked out you meant.** The review's sentences said another way and
  understood now reach the fix loop: one night had eight, and it drafted none.
- **The detailed log keeps all of an exchange where you kept talking after a pause.** Its second half was lost.
- **Puck no longer tells its model it runs on an ESP32 with a round screen** while you talk to it on your watch.

## [1.19.0] — 2026-12-21

### New features

- **Puck fixes its own code overnight when it didn't understand you, and you approve each fix on your watch.** The
  nightly review finds what Puck missed; at night the box's own model suggests a new wording for one of Puck's
  patterns, Puck writes the change itself, and all of Puck's tests check it in a copy of Puck. Nothing changes until
  you approve it on your watch's screen: "A fix is waiting" at the top opens it, and Approve takes a second tap. Never
  by voice. Puck then restarts with it, and if it can't start, it puts its old code back by itself. "Undo the last
  fix" takes one out again. (Watch app 1.6.19)
- **"What's waiting for me?"** Puck lists the fixes waiting and the skills it drafted from your wish list, and
  mentions them once, after your first question the morning after.
- **Turn on a drafted skill by voice.** "Turn on the coin flip skill", to your own watch or puck: Puck says what it
  does, and turns it on when you say yes. "Decline the coin flip skill" deletes it.

## [1.18.1] — 2026-12-21

### Bug fixes

- **A machine's name heard wrong still finds the machine, and the model no longer makes up how one is.** Puck's ear
  writes "Jacques" as "Jack", and the model, asked how "Jack" was doing, answered with another machine's numbers from
  earlier in the conversation. Now a name that sounds like one of your machines' is matched by its sound: a
  question is answered, the machine named first, and an act is offered and waits for your yes. Only a word no
  dictionary has counts as a name heard wrong: "how's the strain doing?" is about a strain, "is the oligo done?"
  about an oligo, and "how's Jake doing?" about Jake, whatever they sound like. The model is told it can't see your
  machines, so it never says how one is.
- **An OT-2 left alone for ten days no longer ends up with a failing health check.** Its server reads a folder that
  the robot's own system clears once nobody has read it for ten days (a slip in Opentrons' startup file puts it in
  /tmp), and from then on the check fails until the robot restarts.
  Puck now reads an OT-2's health every six hours, which keeps the folder, and asks nothing else of it.

## [1.18.0] — 2026-12-20

### New features

- **Puck can check on your machines.** Ask "how's Jacques?", "what's the Prusa printing?", "how long left on
  Branzino?" or "how are my machines?", and Puck asks each one. It reads the OT-2 through its robot server, the Prusa
  through PrusaLink with the same password your own prints use, the Elegoo through its own local
  protocol, the reShape incubator through reShape's cloud once you have a key, and your computers through a small
  agent of Puck's. Only machines you enrolled are listened for.

- **Puck may switch Jacques' lights and pause a print, and nothing more.** "Turn on Jacques' lights", "pause the
  Prusa" or "pause the print": Puck says what it is about to do, then does it. Starting a run or a print is never
  offered. "Stand down" stops every act, and the nightly drafting, until you say "stand up".

### Hardening

- **On your computers, Puck can run one small agent and nothing else.** Its key is locked to that agent: no shell,
  no forwarding, and every call is written down on the computer. Deleting one line shuts Puck out.

## [1.17.0] — 2026-12-20

### New features

- **You can teach Puck a routine by voice.** Say "when I say gel time, set a 45-minute gel timer and note that the
  gel started", and from then on "gel time" does both, in order. Puck says back what it understood of each step, so
  a step it heard wrong is caught at once. "What routines do you know?" lists them, and "forget the gel time routine"
  deletes one. A step can only be something you could have said yourself: timers, a note, the to-do list, the light,
  the screen and the volume, each done exactly as if you had said it, with all its checks. Words that already mean
  something when you talk, like "yes please", "go on" or "next", can't start a routine. Routines live in routines.md
  in your notebook, where you can edit them.

- **Puck keeps a wish list, and drafts a skill for each wish overnight.** Say "I wish you could read the plate
  reader", and it goes on the list in wishes.md in your notebook. At a quarter to four, when nobody has talked to
  Puck for ten minutes, the box's own model drafts a skill for each new wish, at most three a night, or asks the one
  thing it needs to know first. Nothing it writes runs: a draft is checked without being run, and waits in your
  skills folder until you have read it and approved it. "What's on my wish list?" says what came of each wish, and
  `tools/puck skills decline NAME` says no to a draft. On the box, its model drafted a coin flip in 15 seconds and a
  converter from OD600 to cells per millilitre in a minute and a half, both right the first time.

### Hardening

- **A skill of yours that runs away can no longer stall Puck.** Each of your skills now runs in a process of its
  own. When it takes longer than half a minute, Puck stops it at once, even a sum that never ends, which a thread
  never could, and starts it again from the approved file the next time it is asked. It runs at a lower priority,
  with a ceiling on its memory, with none of Puck's keys and nothing of Puck's memory in reach.

## [1.16.0] — 2026-12-20

### New features

- **A voice can be higher or lower and still be the same voice.** A voice's recipe now has a pitch, in semitones.
  Kokoro works out a melody for each phrase and then speaks it; Puck now sits between the two and moves the melody,
  so the throat stays the same: a deeper voice, not a recording slowed down. Asked for anything from an octave down
  to an octave up, four voices landed within a twentieth of a semitone, as long as before and as easy for the
  recognizer to follow. The voices you already have are untouched, to the last bit of their sound. A graphics card's
  voice doesn't take a pitch yet, so there such a voice is spoken by the processor.
  `puck-voice try --mix am_onyx:1 --pitch -3`.

- **A voice can be flatter or livelier.** Inflection is how far the melody moves around the middle of each phrase:
  at 0 it is one note, at 1 the voice's own, at 2 twice as lively. TARS and CASE were as level as blending could
  make them; now any voice can be as level as you like.

- **A voice can be a bigger or a smaller speaker.** The formant setting, in semitones, moves the size of the speaker
  and leaves the pitch where it is. The pace can drift a few percent at its ends, because Kokoro's speed moves in
  steps.

- **You can make a voice by ear, in a web page with dials.** The voice tuner (`voice-tuner/`) runs Puck's own speech
  model in the browser: all 28 voices and Puck's ready-made ones to start from, a blend of up to four, dials for
  pitch, inflection, formant and speed, a tone curve to drag, any sentence you type, and the measured pitch and pace
  after every try. It needs no Puck and no install, and nothing you type leaves the browser. What it saves is a small
  file that says how to apply it, for you or for the model that looks after your Puck. Another speech model can be
  added to it as one file.

- **`puck-voice apply` gives Puck a voice made there.** It keeps the voice and switches to it, or only keeps it with
  `--keep`. If the Puck it reaches is too old to know pitch, inflection and formant, it says so instead of dropping
  them without a word.

### Bug fixes

- **`puck-voice` finds a Puck on another machine the way the other tools do.** It had to be told where each time.
  It now reads where Puck is from `~/.config/puck/box`, as `tools/puck` and `tools/puck-log` do, and looks on this
  machine when nothing says otherwise.

## [1.15.0] — 2026-12-20

The first public release, 1.0.0, was taken from version 1.9.1 of the system Puck comes from. From here on the
versions are that system's own, which is why this one is 1.15.0, and why notes elsewhere speak of 1.13 and 1.14.
The watch app is 1.6.18.

### New features

- **Puck runs on any machine that can hold a ~35B model.** Ollama, llama.cpp's `llama-server`, LM Studio and vLLM
  all work (`PUCK_MODEL_API`, `PUCK_MODEL_URL`, `PUCK_LOCAL_MODEL`). `tools/install` sets Puck up on Linux or macOS
  with every download pinned and checked against its sha256, and `python -m puck_server.hardware` says whether a
  machine is enough, and why.

- **Delete anything you said to Puck, for good, and check that it is gone.** Say "forget what I just said", or use
  `tools/puck-forget` for some words, a day, everything it heard, or a factory reset. It deletes from every place
  Puck keeps anything, what it learned from it included, then reads every file again, and gives you a receipt with
  no words in it that can be checked again later. What it can't promise is written down beside it.

- **Puck keeps its own log, and a rich log to learn from.** The system journal no longer gets your words: Puck's own
  log does, on its own machine. The rich log keeps each exchange whole -- what was heard, what the model was shown
  and wrote back, every page a search found -- so you can find out why it answered as it did. `PUCK_RICH_LOG=off`
  keeps none.

- **Ask Puck from an iPhone or an Apple Watch.** A Siri Shortcut sends what you say to the same Puck, with the same
  conversation, notebook and memory, and reads the answer out.

- **A ready-made watch app**, on the Releases page, set up with one adb line. The app fits Galaxy-sized screens and
  runs on Wear OS 3 and up.

- **The watch's tile is Puck itself**, breathing and blinking, with your timers around it, and a tap anywhere talks.

### Fixes

- **On a network that isn't home, Puck stays quiet.** It doesn't say where it is there, or give a token to a device
  that isn't paired. Home networks are known by their router (`python -m puck_server.homenet`).

- **A Shortcut's token opens one door**: the https address from away by default, or plain http at home only, so one
  overheard at home can't be used from the internet.

- **Only a paired watch follows Puck to a new address**, and only on an answer signed with its own key; an unpaired
  one talks only to the address it was set up with, on its own Wi-Fi.

- **Nothing Puck hears or says goes to swap**, which may not be encrypted, where a deleted word could outlive its
  deletion.

- **When earbuds go mid-answer, the last of it is said again at once** on the watch's own speaker, not after all the
  voice already on its way.

- **The first answer after a restart no longer waits** while the model reads the conversation twice.

- **"What is 15 percent of 240?" is answered once**, not "36 is 36".

- **Your watch prefers home Wi-Fi** to the phone's connection when it can reach Puck both ways.

- **A model server that splits its thinking marks, or keeps a stream open without a word,** no longer loses the
  answer or leaves you waiting for ever.

## [1.0.0] — 2026-12-19

### New features

- **Puck is open source.** This is the first public release: the server, the Wear OS app (1.6.11)
  and their tests, taken from a system used every day at one lab bench, with that lab's data removed.

- **Talk to it from your wrist.** Tap the watch and ask. Timers ring on the watch itself, three taps
  make it stop talking, and pressing the crown always quiets it.

- **Lab maths that is worked out, not guessed.** Dilutions, molarity and grams to weigh are
  calculated in code. A strength the language model states from memory is not spoken unless a page
  it read, or you, said it.

- **A lab notebook by voice.** Start an entry, talk, and end it; notes, a to-do list and protocols
  read step by step work the same way, and none of it ever goes into a web search.
