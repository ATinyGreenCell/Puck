# Puck on the wrist (Wear OS)

A small Wear OS client for the same server as the puck: tap to talk, Puck answers
through the watch, and timers it sets are real watch alarms that vibrate until stopped (90 s at a time,
and again every three minutes, four times in all). **Three quick taps make Puck quiet at once** (Quiet.kt): the voice, the microphone and the
conversation end, and tapping on doesn't set it off again. Leaving Puck (the crown, another app) does the
same; lowering the wrist doesn't. (Left while it was still thinking, it stays silent but the timer that was
asked for is still set: ten seconds at most.) A long press puts Puck away; the tile and the watch face's complication
bring it back. One app
for any Wear OS 3+ watch (Galaxy Watch 4 and later, every Pixel Watch).

- Same voice protocol as the puck: config check at `http://<puckServer>/xiaozhi/ota/` for the
  voice URL and token, then the WebSocket, `listen start`, Opus both ways through the watch's own
  libopus (MediaCodec, c2.android.opus.*: native, not a Java port).
- **The microphone is on from the tap**, about 30 ms later, with a tick on the wrist; the screen says "Go ahead"
  while the connection is made, and what is said meanwhile goes along (PuckClient.startMic). A tap then ends it,
  a tap while it listens means "that was all". Two short buzzes: it didn't work, and the screen says why.
- **A lab entry** ("start a lab entry"; server/README.md, "The lab notebook"): the screen shows an open book and
  "Writing. Tap when done", and the microphone goes back on by itself once Puck has said "Go ahead" (the server's
  `tts stop` carries `"listening": true` whenever it is your turn). If a call or the crown cuts it off, the book turns amber
  with a "Go on" button, and two short buzzes, once, when Puck is back on the screen. The server says how an entry stands with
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
  way, the amber button starts the step's timer. It never speaks, never finishes a protocol, and after four
  hours the first flick only says where you are. Steps turned out of reach are told at the next
  conversation, and count unless the protocol was moved by voice since. While a timer rings, a flick stops it.
  The limits of a flick are at the top of Motion.kt; `adb logcat -s PuckWrist` shows each movement judged.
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
- The wearer's readings (Body.kt: heart rate, steps, activity) are logged in pieces of 64 KB, sent
  when Puck is next used, and deleted only when the server says a piece is on disk
  (`{"type": "body_log", "id", "entries"}`, answered `{"type": "body_log", "id", "saved": true}`).
  Up to 16 MB waits on the watch, then the oldest goes.
- Wi-Fi only while talking: the app asks Wear OS for Wi-Fi when tapped and lets it go when the server
  closes the conversation, so the watch drops back to Bluetooth and its battery isn't spent on a
  radio held up for nothing.
- Away from home it goes through Tailscale Funnel, as the puck does (Way.kt; server/README.md, "Away
  from home"): over any Wi-Fi the watch knows, or over the phone's connection (Bluetooth) when there is
  no Wi-Fi after 3 s or it leads nowhere (then for 15 minutes the phone goes first, without the wait). If the watch's own address can't be on the server's network it
  doesn't try the LAN at all. The readings wait until an answer is done, so they don't slow it.

## Pairing it for away from home

Once per watch. Opened unpaired, the app shows `puck-net pair 4F2A91` at the top: run that (tools/puck-net)
on the server. The key is the watch's own, made on first use, kept in the app's storage (reinstalling
the app means pairing again; an update doesn't), and only ever sent over https. Once paired, an answer
on a LAN counts only if the server signed it for the number the watch had just sent, so another machine at
the same address on some other network gets nothing. `puck-net unpair <device>` for a lost watch: its
key is dead at once, and a conversation from away ends.

Server address: `puckServer` in gradle.properties (default 192.168.1.10:8000, a placeholder: change it), and the same address
in app/src/main/res/xml/network_security_config.xml (the only one allowed without HTTPS). From away:
`puckAway` (default https://your-server.your-tailnet.ts.net, a placeholder too: your server's Funnel name).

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

Its sensors can be fed through its console (`sensor set acceleration x:y:z`), fast enough for the instruments; the
gyroscope's values often arrive only once a second, so a flick that isn't noticed there proves nothing.
`PUCK_CLOUD=folder ../tools/watch-build :app:testDebugUnitTest` writes every shape's dots as CSV, to look at without any watch.

## Build and install

Needs JDK 17 and the Android SDK (platform 35, build-tools 35), found through JAVA_HOME and ANDROID_HOME
(tools/watch-build falls back to ~/.local/jdk and ~/Android/Sdk, and caps the build's memory with systemd-run:
elsewhere, `./gradlew :app:assembleRelease` here does the same build). The watch needs Developer options and
Wireless debugging on. Then:

    ../tools/watch-build              # release (a debuggable build runs much slower on the watch), in 4 GB at most
    adb pair <watch-ip>:<pair-port>   # Developer options > Wireless debugging > Pair new device
    ../tools/watch-install            # finds the watch and installs it; --wait: as soon as the watch turns up
