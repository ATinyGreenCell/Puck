# Puck on the wrist (Wear OS)

A small Wear OS client for the same server as the puck: tap to talk, Puck answers
through the watch, and timers it sets are real watch alarms that vibrate until stopped (90 s at a time,
and again every three minutes, four times in all). **Three quick taps make Puck quiet at once** (Quiet.kt): the voice, the microphone and the
conversation end, and tapping on doesn't set it off again. Leaving Puck (the crown, another app) does the
same; lowering the wrist doesn't, nor does a timer going off. (Left while it was still thinking, or with the crown right after the last word, it
stays silent but the timer that was asked for is still set: ten seconds at most.) A long press puts Puck away; the tile and the watch face's complication
bring it back. One app
for any Wear OS 3+ watch (Galaxy Watch 4 and later, every Pixel Watch). It is laid out on the Pixel Watch 4's 240 dp
screen; on any other the words, the gaps round them and the tile's ring go with the screen's width (`TileFace.scale`,
held between 0.8 and 1.2), as the cloud and Puck's picture already did, so a 40 mm Galaxy Watch (396 px, 198 dp) gets the
same screen, smaller, instead of words that ran into the ring and a protocol step that ran into its own heading.

- Same voice protocol as the puck: config check at `http://<puckServer>/xiaozhi/ota/` for the
  voice URL and token, then the WebSocket, `listen start`, Opus both ways through the watch's own
  libopus (MediaCodec, c2.android.opus.*: native, not a Java port).
- **The microphone is on from the tap**, about 30 ms later, with a tick on the wrist; the screen says "Go ahead"
  while the connection is made, and what is said meanwhile goes along (PuckClient.startMic). A tap then ends it,
  a tap while it listens means "that was all". Two short buzzes: it didn't work, and the screen says why.
- **The way to Puck is got ready before the tap** (since 1.13.0; Ready.kt). From a tap to "Listening" is six round trips, which
  over the phone's link took 0.4 to 1.4 s, and only the last two need the tap. So the watch finds Puck and connects to it as the
  wrist comes up, and the tap talks over that connection. It learns of the wrist through Puck's tile, which Wear OS asks for anew
  0.1 s after the screen is lit, about once a minute at most; so the tile has to be among the watch's tiles (the third of three
  was asked for as well as the first, on a virtual watch). On Puck's own screen it goes without the tile, for as long as that is
  lit and nobody talks.
  - Before the tap it is the config check, and that is all: no microphone, no conversation, no Wi-Fi woken, no alert used up.
  - It is a head start and no more. If it leads nowhere by then (the network gone, Puck restarted), the way is found as ever: at
    once if that can be told, else beside it after 0.6 s. What was given up on can still reach Puck later, so the app numbers its
    voice channels (`X-Puck-Try`), and Puck turns away one that comes in behind a later one.
  - It is good for a minute. Then its connection is closed, at the latest as the wrist comes up the next time.
  - Not on a watch that is dark or locked, or with Battery Saver on, nor before it is paired; and once 200 were begun with no tap in
    between, no more until there is one. Each is under 10 kB over the phone. (On Wear OS 7 Battery Saver is a mode of the watch's
    own, which Android's `isPowerSaveMode` knows nothing of: it is read from the setting `battery_saver_mode`.)
  - The question at home crosses the Wi-Fi unencrypted, with this watch's Device-Id. So before a tap it is asked only on a Wi-Fi where
    Puck has answered this watch before, which the app knows again by the address that the watch has there. Where Puck could be and
    hasn't yet, nothing is got ready: the first tap goes and sees.
  - Without the phone the Wi-Fi may only be coming up with the wrist. It is waited for, for ten seconds, until the watch has an
    address on it.
  - Puck's log says of every tap whether it had one, how many were begun since the tap before, and why it wasn't taken if it
    wasn't: "got ready 4.1 s before the tap ... 12 begun since the tap before". The nightly report counts them. ("None begun", time and
    again: Puck's tile isn't among the watch's tiles, or Battery Saver is on.)
- **The tile is Puck itself** (Glance.kt, `TileFace`): a still of the app's own cloud at rest, which Portrait.kt
  draws from Cloud's first frame the way CloudView's shader would and hands the tile as a PNG. The tile's renderer
  makes it breathe and blink (a second picture with the eyes shut, shown for a moment every four seconds), so
  nothing of Puck's runs for that while it is on the screen. A tap anywhere opens Puck already listening, and the app opens
  on that same small Puck and grows it into what Puck is doing (CloudView, `opening`). The next timer is a ring of
  dots lit for the share still to run, with its countdown at the top, both kept going by the renderer by the
  second: one live arc cut into dots by black arcs between them, because the renderer refuses more than a few
  hundred live-value steps in all (sixty dots each with its own froze the countdown). Heart rate and steps below.
  On older watches the tile does what their renderer can (`adb logcat -s PuckTile` says which it has): below 1.400 Puck
  sits still, eyes open (the Wear OS 5 emulator's says 1.300); one without live values at all (the Wear OS 3
  emulator's, 1.0) gets a ring of round dots lit for what was left when the tile was asked for, again each minute, and
  "pcr at 3:22" instead of a countdown that would stand still. The Wear OS 4 emulator's renderer says 1.0 too but counts,
  so from Android 13 on the tile counts whatever the version says.
  The icon is Puck in dots too (`tools/puck_icon.py` writes it): the launcher, the screen the watch shows while
  Puck starts, the timer notification, the watch face's mark and the complication, which tint it one colour.
  `PUCK_TILE=folder` with PortraitTest's `draw()` writes the pictures, the tile picker's preview among them, which a
  test keeps in step with Cloud.
- **The red button** (since 1.11.0; RedButton.kt, RedFace.kt; server/README.md, "The emergency stop"): at four o'clock on the
  tile and on every screen of Puck's, a timer's alert too, always in the same place, for as long as there is a machine that
  Puck can stop. (Not while the watch is a light or a gauge: a tap anywhere ends those first.) What else a finger is meant to
  hit keeps clear of it. It acts as the finger comes down, over a locked watch too, and needs no conversation:
  - A press goes over every way to Puck there is, at once: at home over Wi-Fi, from away, over the phone's link, and through a
    conversation that is open. It carries a number, so that it counts once. No answer for 0.6 s, and it goes out again beside
    itself, for a minute, over a connection of its own and, from away, to the next address of Puck's name. After 2 s without
    one the watch buzzes and says "I can't reach Puck! Stop them by hand!", and goes on trying; pressed again, it says so again.
    From a timer's alert it goes out before Puck's own screen is up, which then takes the same press on by its number.
  - Then its face: every machine and how it stands, as Puck hears it from the machine itself, and Resume and Kill, held down
    for 0.7 s (the button fills up, and so do the dots at the edge). Each says whom it is for: a machine that is tapped is the
    one, and stays it until they tap again, so that Kill held down once more never ends the other machine's job. The order
    names the machines that the button does, always. They need the watch paired and unlocked, and they go by what was on the
    screen as the finger came down: if anybody has frozen something since, Puck does nothing.
  - Nothing moves under a finger: Resume (or Done) and Kill each have their place, and so has each machine for as long as it is
    that freeze. A button that has only just come up, or is for others than a moment ago, is faint and takes nothing for 0.8 s.
  - A tap beside it all puts the face away, and a line at the top says how it stands: "Jacques is frozen", "Not all stopped". It
    comes back by itself for a machine that has to be stopped by hand, and for an order that nobody answered. With the wrist
    down each such machine is felt too, and all of them stand in the notification.
  - Nothing is said to be frozen that nobody knows about: 5 s without an answer from Puck, and the face is grey, with when it was
    so and no buttons; after 8 s it says that Puck isn't answering.
  - It is felt over a timer that rings (which goes on after it). That timer's alert doesn't cover the face: it is named on it.
  - A freeze from somewhere else (the dashboard, another voice) brings the face up too: at once in a conversation, within five
    seconds with Puck on the screen, and otherwise as soon as Puck is opened.
  - From the tile, with Puck closed, it takes about a second until the machines are told (1.0 s on the emulator, 2026-12-25). On a
    dimmed screen the first touch only wakes the watch: the system keeps that one to itself, whatever is under it.
- **A lab entry** ("start a lab entry"; server/README.md, "The lab notebook"): the screen shows an open book and
  "Writing. Tap when done", and the microphone goes back on by itself once Puck has said "Go ahead" (the server's
  `tts stop` carries `"listening": true` whenever it is your turn). It goes on behind the watch face, which takes Puck's
  place by itself after a while: only Android's microphone mark shows it there. If a call or the crown cuts it off, the book
  turns amber with a "Go on" button, and two short buzzes, once, when Puck is back on the screen. The server says how an entry stands with
  `{"type": "note", "state": "open" | "saved" | "left" | "none"}`; the button answers with `listen start` and `"note": "go on"`.
- Puck's voice is shaped for a watch speaker (Audio.kt, VoiceShaper): cut below 350 Hz, a lift at
  2.5 kHz, a compressor and a limiter, played on the assistant path (the loudest of four, measured).
- The watch is its own device to the server (a made-up, locally administered MAC as Device-Id) but
  the same Puck: its hello says which body it is (server: bodies.py) and the conversation is shared
  with the puck. Timers set from it live on it (`self.timer.set/cancel/list`, the puck's own tools,
  answered the same way).
- **The cloud** (Cloud.kt, CloudView.kt, Screen.kt's Looks): 1,100 dots, each on a spring to its place in the
  shape of the moment, in that moment's colours. Puck himself when idle, a galaxy while connecting, a ball
  that ripples with your voice, DNA while thinking, a wave while speaking, a heap of dust when something is
  wrong; and what was asked about: a heart at your pulse, the battery, the signal, an hourglass. While Puck
  searches and tells what it found: a turning globe for the web, an open book for your notes and past conversations. Dots around the
  edge run down with the first timer. 30 frames a second in a conversation, 20 idle, none when dimmed.
- **Protocols on the wrist** (Protocol.kt): the server sends every step once, so the wrist turns the pages
  itself, connected or not: **a flick of the wrist** (out and back) is the next step, the arrows go either
  way, the amber button starts the step's timer (again too, once that one is over). It never speaks, never
  finishes a protocol, and after four hours the first flick only says where you are. Steps turned out of reach
  are told at the next conversation, and count unless the protocol was moved by voice since. While a timer rings,
  a flick stops it. The limits of a flick are at the top of Motion.kt; `adb logcat -s PuckWrist` shows each
  movement judged.
- **A machine's reading** (Readings.kt, 1.6.23): the server's `self.screen.reading` puts a measurement up, the
  NanoDrop's DNA concentration first: `{"title", "value", "unit", "lines": [up to 3], "note", "curve": {"x0", "dx",
  "y": [up to 1000 numbers, null for a missing one], "marks": [up to 6]}, "seconds"}` (default 300, kept within
  5-1800; 0 takes it down). Answers `{"shown": true}`, or false with a reason (nothing to show, seconds not a number).
  The cloud's dots become the curve (Shape.Curve), whiter the higher, with faint dotted marks and their labels under
  it; the number above, the lines and an amber note below. A newer reading takes its place; a tap scatters the dots and
  puts it away (and, while Puck is still saying it, stops Puck, as a tap then always does); so do its time running out,
  three taps, and a new question. Dimmed, the curve holds still in grey. Without a curve the number has the middle and
  the dots make way at the edge, as for a fix. An older app answers "Unknown tool: self.screen.reading".
- **Instruments** (Gauges.kt, Motion.kt): "how fast is the shaker" (strapped to the platform: accelerometer, with the
  width of the circle, to compare with the shaker's plate), "how fast is the stir plate" (a hand's width away: the
  compass feels the bar's magnet; 1,400 rpm at most, above 1,500 it would read too low), "how bright is it
  in here" (lux, unchecked against a meter). Live until a tap, five minutes at most.
- Battery, volume, Wi-Fi signal, brightness, a flashlight and blackout mode are the watch's own (Device.kt),
  also under the puck's tool names. Brightness is Puck's screen only, until Puck is closed. How loud the room
  is comes from the microphone's level, roughly (server: bodies.say_room), and how loud *they* are from the
  question that asked (bodies.say_voice). What only the puck has (a wake word and the check of it, a
  microphone gain to set, its screen's faces), Puck says to ask there; and asked how the two differ ("what
  can you do that the bench puck can't?") it says so from the same list the refusals come from
  (server: abilities.differences, held to session.PUCK_ONLY by tests).
- **Blackout mode** (since 1.6.10): Puck's own screen in red only and dim, for a room kept dark; until "back
  to normal colours": written down (Device.kt), so it is still on when Puck is opened again, when the watch
  restarts, and when a timer rings (the alert is drawn through the same red, at the same dim level: it is the
  screen most likely to light a dark room). It keeps a brightness of its own (15 percent to begin with),
  which "brighter" and "dimmer" move while it is on. The red is put on twice, because the screen is drawn
  twice: the words by Compose, through one layer (Screen.kt, `redOnly`), and the cloud by the graphics chip
  on a surface of its own, where no filter over the window reaches it (CloudView's shader). Both use
  `Device.RED_ONLY`. A white flashlight asked for meanwhile is white. Puck's tile is red only too (since
  1.6.11), at the watch's own brightness; the watch face and the rest of the watch are not Puck's to change. Neither the flashlight nor blackout mode is said aloud when
  it works: the server carries them out and says nothing (session.py, `Quietly`).
- Timers survive a restart of the watch (BootReceiver): Android forgets alarms, so they are asked for
  again, and one whose time passed meanwhile rings at once and says how late it is. One cut off while ringing
  rings again; one that rang itself out long ago doesn't. Leaving the alert with the crown only quiets it, Stop,
  a swipe, a flick or a tap on Puck ends it.
- Printer alerts (PrinterAlert.kt; server: machines/alerts.py) come from a check in the background, every 20 s while
  something prints and every 5 minutes otherwise; with the watch asleep and nothing printing, about every quarter of an
  hour. It names the last 30 the watch was given (`"alerts": true, "alerts_had": [ids]`): the server gives an
  alert until it is named, so one lost on the way comes again, and none buzzes twice. The answer says which of those are
  still so (`"alerts_still": [ids]`). An alert's notification stays until Puck has said it to the end or a tap stopped it,
  it was swiped away, or it is over; with no word from the server, for an hour at most.
- A reminder for another day ("remind me on Friday to order agar"; server: reminders.py) comes by the same check, as an alert
  of `"kind": "reminder"`. The watch calls it one, taps twice instead of ringing like an alarm, and has a notification channel of
  its own for them. On a locked watch neither the notification nor Puck gives away what it is about. The server says when to
  ask again, so that the check falls close to the time it is for.
- The wearer's readings (Body.kt: heart rate, steps, activity) are logged in pieces of 64 KB, sent
  when Puck is next used, and deleted only when the server says a piece is on disk
  (`{"type": "body_log", "id", "entries"}`, answered `{"type": "body_log", "id", "saved": true}`).
  Up to 16 MB waits on the watch, then the oldest goes.
- Which way (Way.kt, `Prefer`): Wi-Fi if it is up. Wear OS keeps it asleep while the phone is near, and waking it takes
  up to five seconds and more, so then the phone's own connection (Bluetooth) goes first: through in about a second. The
  other way is tried a second later, or at once if the first leads nowhere, and whichever answers first has the
  conversation. Wi-Fi is held only while talking over it, so the battery isn't spent on a radio held up for nothing.
  The hello says what a start took and over what; the server logs it ("the watch was through 1.1 s after the tap ...") and
  counts it in the nightly report.
- Anywhere but on the LAN it goes through Tailscale Funnel, as the puck does (server/README.md, "Away from home"), the
  config check and the voice over one connection. If the watch's own address can't be on the server's network it
  doesn't try the LAN at all. The readings wait until an answer is done, so they don't slow it.

## Pairing it for away from home

Once per watch. Opened unpaired, the app shows `puck-net pair 4F2A91` at the top: run that (tools/puck-net)
on the server. The key is the watch's own, made on first use, kept in the app's storage (reinstalling
the app means pairing again; an update doesn't), and only ever sent over https. Once paired, an answer
on a LAN counts only if the server signed it for the number the watch had just sent, so another machine at
the same address on some other network gets nothing. Nor does one that passes the watch's question on to the real
Puck and its answer back: the token for the voice isn't in it, the watch and the server each work it out from the key
(`ServerCheck.sealedToken`; an older server still sends one, and that counts too). `puck-net unpair <device>` for a lost watch: its
key is dead at once, and a conversation from away ends.

Server address: `puckServer` in gradle.properties (empty in this repository, so the app is set up on the watch,
below; to build one in: your server's address and port, such as 192.168.1.10:8000); from away, `puckAway`. Or set them on
the watch itself, which wins over both (below). Plain HTTP may go to any address (network_security_config.xml), so the
code holds it to Puck: the voice goes only to the host that answered the question it was named in.

**Following Puck to a new address** (Find.kt): only a paired watch does. When the address it has leads nowhere on
Wi-Fi, it looks for `_puck._tcp` on that network (the server announces itself: announce.py) and asks each one found on
the watch's own subnet. Only an answer signed with the watch's own key counts, and only then is the address kept, as a
cache: at its first failure it is forgotten and the address set up is tried again. The look runs beside the question,
never holding it up, and what it finds is there for the next one. An unpaired watch talks only to the address it was
set up with, and believes an answer there only from an address on its own Wi-Fi (a name that leads off it is refused).
When the address is a name, the voice goes to the very address that answered, not wherever the name leads next.

## A ready-made build (no addresses built in)

Built from the sources as they are, the app has no addresses in it, and says so when tapped. Two commands, with the
watch on adb (`adb pair`, under Build and install):

    ../tools/watch-install puck-watch.apk
    adb shell am broadcast -a net.puck.watch.SETUP -n net.puck.watch/.Setup --es home 192.168.1.10:8000 --es away https://name.tailnet.ts.net

(`adb install` alone would do too, but then no later version could put itself in: "Over the air", below. A later ready-made one goes
to your server, `../tools/watch-publish puck-watch.apk`, and the watch fetches it from there.)

`home` is the server's address on your Wi-Fi (an IPv4 address or a host name; port 8000 unless you give another),
`away` its https address from away (Tailscale Funnel), if it has one. Leave one out to keep it as it is; give it empty
(`--es away ""`) to take it away. `am broadcast` prints what the watch has now, or why nothing was changed. Only adb's
shell, root and the system can send it: the receiver asks its sender for android.permission.INSTALL_PACKAGES, which no
app can be given (not even with `pm grant`, as DUMP can be). A home address that can't be a server on your Wi-Fi
(localhost, 127.x, 0.x, broadcast, multicast, 169.254.x, a number written any other way than a.b.c.d) is refused, and
so is anything but a string. A new away address is another server: the watch pairs again there. If the server's address changes, set it again the same way: a watch
follows its Puck to a new address by itself only once it is paired.

## Trying a change without the watch

`../tools/watch-build :app:testDebugUnitTest` runs Way.kt against a stand-in server with real TLS, and the app's own
PuckClient and Timers against another (src/test/java/android: the few Android classes they touch, standing in),
with StormTest tapping, leaving, hanging up and losing Wi-Fi at random (`ROUNDS=500 SEED=7` for more). To try the way in
from away while at home, build with a LAN address the watch can't be near, then put the real one back:
`../tools/watch-build :app:assembleRelease -PpuckServer=10.99.99.99:8000`.

A Wear OS emulator (`system-images;android-34;android-wear;x86_64`) runs all of it. Point both places
above at 10.0.2.2 and a stand-in server on this machine, and connect its Wi-Fi first (`adb root`, then
`adb shell cmd wifi connect-network AndroidWifi open`; `adb shell dumpsys battery unplug`, or the charging
screen covers it). `adb shell dumpsys vibrator_manager` shows
whether a timer really buzzes and whether Stop really ends it: on 2026-12-15 that found a Stop button
that stopped nothing, because Android only cancels a vibration through the context that started it.

Setting one up in a throwaway folder (5 GB, deleted afterwards; as done on 2026-12-19 to look at blackout mode):
`sdkmanager --sdk_root=$DIR emulator "system-images;android-34;android-wear;x86_64"` with `licenses/` copied
in from the real SDK; `avdmanager` only looks in the SDK it lives in, so copy `cmdline-tools/` into `$DIR`
too and run that copy; the emulator refuses an SDK without `platforms/` and `platform-tools/` (empty ones
do). Then `emulator -avd NAME -no-window -no-audio -gpu swiftshader_indirect -port 5584` and **every adb
command with `-s emulator-5584`**: the real watch is often connected at the same time. Build the copy that
goes on it with `puckServer=10.0.2.2:9` (the app as built for the watch talks to the live server the moment
it is opened). `adb exec-out screencap -p` takes in the cloud's own surface as well. The screen goes to
ambient within seconds, where everything is drawn grey and still: `input keyevent KEYCODE_WAKEUP` first, or
the screenshot is of that (it took a while to see why blackout mode looked dimmer than its arithmetic).

The tile, on the Wear OS 6 image (`system-images;android-36;android-wear-signed;x86_64`, 2026-12-20; give the AVD
the watch's 480 x 480 at 320 dpi and `hw.lcd.circular=true`): `am broadcast -a com.google.android.wearable.app.DEBUG_SURFACE
--es operation add-tile --ecn component net.puck.watch/net.puck.watch.PuckTile` (and `remove-tile --ei index 0`;
there is no `show-tile`), then `am start -a android.intent.action.MAIN -c android.intent.category.HOME` and a swipe
from right to left. `KEYCODE_HOME` opens the app list instead, and a force-stop takes the tile out of the carousel
until it is added again, so the swipe lands on the watch's own Timer tile (a tap there starts a real timer). The
signed image has no `adb root`: for timers and wrist readings to show, install the debug build and write
`shared_prefs/timers.xml` and `body.xml` through `run-as net.puck.watch`. `pm grant` every permission Puck asks for
first, or its question covers the screen. The tile renderer logs `Dynamic type expression limit reached` when a
tile has too many live values, and then nothing on it moves: check for it. `screenrecord` while tapping shows
what a tap does frame by frame. A touch that does nothing there may never have reached the app: the image's sensor service
dies again and again, and each time the watch needs up to five seconds more to wake up, and until then the system throws
every touch away (`Dropping event (non-button event in ambient mode)` in the log: 2026-12-25, when the red button on the
tile seemed dead). Look for that before looking for a fault of Puck's. The first Wear OS 7 image (`android-37.0`) doesn't come up
at all on this computer (its display process crashes in a loop); the one of 7.1 (`system-images;android-37.2;android-wear-signed;x86_64`)
does, and is what the Pixel Watch 4 runs.

The app's own update, on that emulator (2026-12-26): build it with `-PpuckServer=10.0.2.2:PORT -PpuckAway=https://10.0.2.2:PORT`, and a second
one of the same code with `-PtrialCode=40` as well (its number, and 1.12.0.40 for a name). The emulator has no Wi-Fi of its own at first, so it goes the way from
away, which is https: put something that speaks TLS in front of the server's listener for away, and have the app trust its certificate with
`-PtrialRes=FOLDER` (a `res` folder with a `network_security_config.xml` of your own). For the way at home, give it a Wi-Fi (`adb shell cmd wifi
set-wifi-enabled enabled`, then `cmd wifi connect-network AndroidWifi open`) and the server `PUCK_PUBLIC_HOST=10.0.2.2`: else that names this
computer's own address for the conversation, and the app takes none but where it asked. `PUCK_AWAY_HOST=10.0.2.2` in front of `python -m puck_server.watchapp
publish < next.apk` has that server take a trial's version, which it otherwise turns away, as `watch-install` does with such a build. The app's clock can't be
turned forward: what counts as a wake is a minute without a touch, or the app's process killed.

Other watches (2026-12-20): round AVDs at 396 px (a 40 mm Galaxy Watch) and 450 px, 320 dpi, on Wear OS 6, 5
(`system-images;android-34;android-wear;x86_64`), 4 (`android-33`, the same) and 3 (`system-images;android-30;android-wear;x86`).
The older images aren't the signed kind, and their watch faces let a quick swipe go by: 600 ms
(`input touchscreen swipe`) gets to the tile. The Wear OS 3 image has Codec2 switched off (`debug.stagefright.ccodec` is 0), so it has
no Opus encoder and Puck can't hear through it; Puck says so instead of "Something went wrong". Whether a real Wear OS 3
watch has one wasn't seen. `./emulator-look SERIAL APK OUT` does the whole look for an emulator that is up: installs
the debug build, allows everything, gives it a timer and wrist readings, adds the tile, takes pictures of the tile and
of Puck's screen, and fails on a crash or on the renderer's `Dynamic type expression limit`. The workflow
(`.github/workflows/watch.yml`) builds the app with addresses that lead nowhere, runs the unit tests and that script on
Wear OS 6 at 396 px, 7 at 480 px and 3, on every change to watch/, and keeps the pictures.

Its sensors can be fed through its console (`sensor set acceleration x:y:z`), fast enough for the instruments; the
gyroscope's values often arrive only once a second, so a flick that isn't noticed there proves nothing.
`PUCK_CLOUD=folder ../tools/watch-build :app:testDebugUnitTest` writes every shape's dots as CSV, to look at without any watch.

## Build and install

Needs JDK 17 and the Android SDK (platform 37.2, build-tools 36; the build fetches them itself if the SDK's licences are
accepted), found through JAVA_HOME and ANDROID_HOME (tools/watch-build falls back to ~/.local/jdk and ~/Android/Sdk, and keeps
the build within 4 GB: elsewhere, `./gradlew :app:assembleRelease` here does the same build). The watch needs Developer options
and Wireless debugging on. Then, the first time:

    ../tools/watch-build              # release (a debuggable build runs much slower on the watch), in 4 GB at most
    adb pair <watch-ip>:<pair-port>   # Developer options > Wireless debugging > Pair new device
    ../tools/watch-install            # finds the watch and installs it; --wait: as soon as the watch turns up. It says so
                                      # when the watch has forgotten this computer and wants to be paired again

and from then on, without adb, Wireless debugging or a hand on the watch:

    ../tools/watch-build && ../tools/watch-publish

## Over the air

The app puts its own updates in (Updates.kt has how, OnWatch.kt what of it is Android's; on the server watchapp.py has the
app and updating.py the conversation). `watch-publish` gives the APK to the server, and the watch hears of it in the answer
to the question it asks before every conversation anyway: which app there is, and its SHA-256, signed with the watch's own
key at home and over https from away.

- **First thing at a wake.** The first use after Puck was left alone for a minute: the update is on the screen ("Updating to
  1.12.1"), is fetched if it wasn't yet, and goes in. Tapped to talk, the microphone is on all the while, and it goes in only
  once nobody has said anything for 2.5 s. The screen is gone for a few seconds; Puck is back as it was, listening if it was.
  Whoever leaves Puck in those seconds isn't fetched back.
- **"I need Puck now":** just talk. Whoever begins to talk is answered, and the update is off the screen for ten minutes.
  "Not now", tapped or said (or a tap beside it), does the same for an hour; "update tonight" or "not before 5" until then,
  "not tonight" until the morning.
- **By itself.** Found in the background, or put off, it goes in once Puck has been left alone for a minute (five, after it was
  put off): with the wrist down, or with "Not now" on the screen for three seconds first. (The background check goes over https, the
printer alerts' too. A watch that has no way from away hears of an update only when it is talked to.)
- **"Update yourself"** puts it in at once.
- **Never** in a conversation, over the red button, a protocol, an instrument or the flashlight, with a timer ringing or about
  to, in a call, below 10 % of battery without the charger, or while a robot arm is moving (the server says so). It looks once
  more in the last moment before Android has it. In blackout mode it waits for the wrist to go down with Puck closed: the watch
  face and the app's icon, which come up while it goes in, aren't red.
- **The red button comes before it.** A press that the update cut off, no machine having answered yet, goes out again as soon as
  the app is back. An alert that came in with the news of an update is given first.
- **As short as it can be.** Android compiles an app after it has stopped the old one, and Puck is gone for that long. So with
  somebody waiting it is told to leave that for the night (`INSTALL_SCENARIO_FAST`). In a quiet moment it does it at once, by the
  profile of what to compile that the build packs where Android looks for one (src/main/baseline-prof.txt; Android 15 and later).
- What breaks off goes on where it was. One that doesn't go in says so in a line, Puck listens again, and it is tried again after
  ten minutes, an hour, then once a day; why, `tools/puck-log` and the dashboard have.
- **A version that can't start** would never fetch the one that mends it. So a job in a process of its own (UpdateJob) looks every
  three hours, and ten minutes after each update, whether the app still asks for updates. If it doesn't, or if the same update
  has been waiting for two days, the job puts in what is published, once the watch is dark and quiet.

`tools/watch-install` is needed once, for what only a computer can allow on a watch: that the app puts updates in
(`appops ... REQUEST_INSTALL_PACKAGES`) and comes back on the screen by itself (`SYSTEM_ALERT_WINDOW`; without it the wrist is
nudged instead). Android itself then takes an update only from the same signing key, never an older version, and without
a question only one that is made for a recent Android (`targetSdk`: 35 or newer on Android 17) and not twice within half a minute.

**Always the build with your Puck's addresses in it.** After an update the app looks for Puck where that build says, unless you set the
addresses on the watch itself (above). One without them, such as GitHub's ready-made one, or with another Puck's, would never find
yours again, and only a computer could mend that. So the watch doesn't take such an app (`tools/puck-log` says why), and `watch-publish`
turns away one that was built for another Puck.

**Keep the signing key.** These builds are signed with the debug key of the computer that made them, `~/.android/debug.keystore`. An
app signed with another one can't update the one that is there: it would have to be removed first, and paired again. A copy of
that one file, somewhere else, is all it takes.
