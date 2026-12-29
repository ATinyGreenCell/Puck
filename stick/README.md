# The Puck stick

A small computer beside a machine that is on no network. It joins the home Wi-Fi, connects to Puck, and passes on what
Puck and the machine say to each other, over the machine's USB or its Ethernet cable. The first is the NanoDrop ND-1000:
"Hey Puck, blank", with no laptop on the bench. All the sticks together are **the Puck net**.

What the machine's bytes mean, Puck knows (`server/src/puck_server/machines/nanodrop.py`): a new machine is a new driver
there, not new firmware here. The stick reads along on a NanoDrop's traffic for two reasons: to say in its log what is
going on, and to know when the lamp is lit. `PUCKIFY.md`, at the top of the repository, goes from a machine on the bench
to one that Puck drives; `MACHINES.md` is about what that asks of the stick.

## The board

Waveshare ESP32-P4-NANO. Its USB-A socket is the machine's, and so is its Ethernet socket, for one that is driven over
that. Its USB-C is power, and the cable to this computer for setting it up. The Wi-Fi is the ESP32-C6 beside the P4:
2.4 GHz only.

This computer has to be let at the USB-C port once (Linux; then unplug the board and plug it in again):

    echo 'SUBSYSTEM=="tty", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="55d3", TAG+="uaccess", ENV{ID_MM_DEVICE_IGNORE}="1"' | sudo tee /etc/udev/rules.d/70-puck-stick.rules && sudo udevadm control --reload

## Setting one up

Once, with its USB-C cable in this computer:

    tools/puck-stick new bench          # its program, its name, its key, the Wi-Fi (the password is asked for)
    tools/puck-stick log                # what it says
    tools/puck-stick net                # what Puck says

`new` builds for the board and chip that are there (ESP-IDF 6.1, tools/idf-env.sh), puts it on in one go, and waits until
Puck has the stick on the line; if that doesn't come, it shows what the stick says of it. Should the cable come out in the
middle, do the same again. `--wifi-here` takes the network this computer is on, `--ethernet on` is for a machine on the
stick's Ethernet socket. `flash` and `setup` are the two halves of it, for a board that is a stick already.

From then on any USB-C charger will do, and the rest goes over the Wi-Fi.

Then tell Puck which machine is on it, once (a record that is there already is replaced; keep its other names):

    tools/puck machines add nanodrop --kind nanodrop --called "the NanoDrop" --address stick:bench --act

On the network it is `puck-stick-bench.local`. It answers to that name (mDNS, UDP 5353) and to a ping, and nothing else
can be asked of it from there: it makes one connection, to Puck, and does what comes through that.

## As many as there are machines

Each has a name and a key of its own: `new pcr` is `pcr-2` when another board is `pcr` already (`--instead` puts it in the
place of that one). They run the same program: which machine is on which is a setting.

    tools/puck-stick net                        # the Puck net: each stick, what it runs, what is on it, what is coming to it
    tools/puck-stick update --all               # the program as it is in this folder, for all of them
    tools/puck-stick update shelf --image FILE  # or a program of its own for one
    tools/puck-stick back shelf                 # the program it had before this one
    tools/puck-stick allow shelf 067b:2303      # the USB devices it serves, when it moves to another machine
    tools/puck-stick ethernet shelf on          # its Ethernet socket is for a machine too, from now on

`update --all` is the one for a new version, and nobody has to think of any one stick, or go to it. It builds a program for
each type of board and chip that is on the net, those that are switched off included, and hands them to Puck: all of them,
or none. Puck keeps them, and from then on gives each stick its own by itself, one after another, as soon as it is connected
and nobody needs its machine: now, or when it is switched on again in a month. It is two minutes or less for each, and the
machine on it can be used the while: the stick waits for it to be free, and then is gone for some ten seconds. The rules
(`server/src/puck_server/machines/sticknet.py`):

- one stick at a time, one with nothing plugged into it before the others, and none whose machine was used in the last two
  minutes or is in the middle of a run;
- a program that crashes or hangs on one stick goes to no other, unless another has kept it already. One that only didn't
  get through to Puck, or whose machine was unplugged just then, is given another two tries there;
- only forward, by the version in `CMakeLists.txt`: a new program needs a new number. A stick that was given another by its
  name, or sent back by hand, keeps that until the next `update --all`;
- whatever goes off in the middle, and whenever, the stick, Puck's machine or the Wi-Fi: it is taken up again by itself.

A new program is on trial. It stays once it has connected to Puck by itself, held that for over a minute, and sees what
was there before, on its USB and on its Ethernet. One that crashes, hangs, or hasn't done that in five minutes makes way for
the one before it, and so does one whose power goes in the middle of its trial: that one is sent again, for a power cut says
nothing of a program. The chip's own watchdog stands behind that, for a program that hangs altogether. `net` says which of
them it was. There is no moment at which pulling the plug leaves a stick with nothing to run: the new program is written
beside the one that runs, checked whole, and then one entry in the flash says which of the two is started.

A program can still turn out bad later: kept with nothing plugged in, say, and then it can't cope with the machine. One
that crashes or hangs three times in a row, each time within ten minutes of its start, makes way in the same way.
Trouble with the Wi-Fi chip or the network doesn't count, nor does a power cut. There is one program to go back to, and
none from the moment the next one begins to come.

A stick that restarted by itself says why when it is back, and Puck's log has it (`tools/puck-log | grep stick`).

When Puck is stopped in the middle of an update, the stick finishes by itself: the trial goes on with the Puck that comes
back, or it returns to the program before.

What still needs the cable: the network's name and password (`setup`), the boot loader, and how the flash is divided
(`flash`). The Wi-Fi chip's own firmware is as it came with the board; nothing here changes it.

Where Puck is, a stick is told once (`setup`). Should the router give Puck's machine another address later, after a power
cut say, it finds it by itself: it knows what that machine is called, from Puck, and asks the home network for that name
(mDNS). Whoever answers has to prove that they are Puck, as always.

## Another type of board

Any with an ESP32-P4 and an ESP32-C6 for its Wi-Fi. The first type is `p4-nano`; another gets a file by its name,
`boards/TYPE`, with what is different there. That is all it takes, and then `tools/puck-stick new NAME --board TYPE`:

    CONFIG_STICK_BOARD="p4-other"               # the file's name again: what its program is for
    CONFIG_STICK_PHY_ADDRESS=1                  # its Ethernet chip: the address, and the GPIO that resets it
    CONFIG_STICK_PHY_RESET=51
    CONFIG_ESP_HOSTED_P4_DEV_BOARD_NONE=y       # its Wi-Fi chip: the pins of the SDIO between the two, and the reset
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_CLK=18      # (or one of the boards Espressif's library knows, in place of all this:
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_CMD=19      # idf.py menuconfig, ESP-Hosted, "Select PCB Board")
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_D0=14
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_D1=15
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_D2=16
    CONFIG_ESP_HOSTED_HOST_SDIO_PIN_D3=17
    CONFIG_ESP_HOSTED_HOST_RESET_GPIO=54

and whatever else isn't as on a P4-NANO (`sdkconfig.defaults`): the flash size, say. Each type has its own build, for each
generation of the chip. A program says what it is for, a stick says what it is, and neither Puck nor the stick puts one on
the other's board; `update --all` sees to all types at once. No second type has been tried on a real board yet.

## A machine on its Ethernet

For one that is driven over a network, where the home network doesn't reach or isn't where it should be. Off until it is
told to; the machine on the stick's USB goes on as before, beside it.

    tools/puck-stick ethernet bench on                  # then plug the machine's cable in
    tools/puck-stick net                                # what is there, and at what address
    tools/puck machines knock stick:bench 7000 7443     # which of these ports answer there, and what each says first

`on` finds out by itself what the cable leads to:

- something there gives out addresses, a router or the machine itself: the stick takes one, like any other guest;
- nothing has, twelve seconds after the cable is in: it is a machine alone, and the stick gives it an address. (Two minutes,
  where the cable led to a network before: after a power cut a router takes that long, and a stick doesn't.) Should
  something there turn out to give out addresses after all, or should there be more than one machine, or a switch that
  makes itself heard, it stops doing so at once: what it must never do is give out addresses on somebody's network.

A machine with an address of its own that can't be changed is met there: `ethernet bench 192.168.0.1/24` is the stick's
address beside it, any other one than the machine's. With `on` the stick says what it hears a machine there go by, which
is the way to find that out. One that asks for an address only as it is switched on has to be switched off and on again.

Puck then opens TCP connections to it through the stick (`server/src/puck_server/machines/wire.py`), and a driver can't
tell the difference from one on the home network. What is on that cable can't reach the home network, nor be reached from
it: the stick passes on what Puck sends, and nothing else.

## What it promises

- Puck and the stick each prove they hold the stick's key before anything is asked or done, and every message after that
  is signed and numbered. The protocol is written down in `server/src/puck_server/machines/sticks.py`.
- It serves the USB devices it was told to and no others (`--allow`, the NanoDrop's by default). It tells Puck when it is
  something else that is plugged in.
- It takes a new program from Puck and nobody else, and starts it only if it is whole, a stick's, and for its type of board
  and chip. Puck is given one only by its own user on its own machine (`tools/puck-stick`, over ssh), whatever else runs there.
- If the connection ends in the middle of something, it does to the machine what Puck asked for when it opened it
  ("lost", in sticks.py): a NanoDrop's lamp off and its arm's magnet released.
- **A NanoDrop's lamp is the stick's own care, whatever Puck asks.** It is next to impossible to replace, and it wears
  out by being lit, so:
  - it is lit only inside a `run` -- steps timed beside the instrument -- that puts it out again within half a second,
    or not at all. A plain write that would light it is refused;
  - nothing is read from the instrument while it is lit. That is what takes it off the USB: four times in four with a
    scan being read during a flash, against not once in nine bursts with nothing read (2026-12-23);
  - right after every "off" the instrument is asked whether its lamp is out, and the run fails if it isn't. It is asked
    again as it is plugged in, after anything goes wrong, every ten seconds while nobody is using it, and before Puck is
    allowed near it at all;
  - one that is lit and shouldn't be is told off, and reset if that is what it takes (three times, then it is reported
    as stuck and Puck says so out loud). One that left lit and hasn't come back within five seconds is reported too;
  - it is lit for at most a minute in any hour, whatever Puck asks for;
  - the stick keeps count of how long it has been lit and how many times, and of how many of those it was found lit with
    nobody having asked. Puck adds that up across restarts into `instruments/<id>/lamp.json` and will say it.
  - the arm's magnet is not held down for more than a minute.
- The same for a machine on its Ethernet: what Puck asked to have sent to it, if the connection ends ("last"), is sent,
  after whatever was half on its way. A machine there that is slow, or silent, or talks without end, holds up nothing on
  the USB: that is what comes first.
- Should its Ethernet ever be what makes it crash, it leaves it off for an hour after the second time in a row, and says so:
  Puck can still be reached, and can switch it off for good.
- A power cut asks for nobody: the stick is back by itself, whichever of it, Puck and the router comes up first, and so is
  what it does for the machine there. (Puck's own machine keeps its disk locked after one until it is unlocked in the Tiiny
  app. Until then the sticks wait.)
- If its radio or its USB port stops answering, it restarts: it is back within a minute.
- It comes back by itself: the Wi-Fi, the connection, the machine unplugged and plugged in, a reset.
- A machine that is slow to start is asked again who it is, until it says. (A NanoDrop takes two seconds, and Espressif's
  USB library asks once.)
- A NanoDrop is sent only the commands it is known to be safe with, and only on 0x02. Its kind has others that write to
  the memory its calibration lives in, and nobody could give that back. The list is in `main/nanodrop.c`.

The key and the Wi-Fi password are in its flash as they are: whoever has the stick in hand can read them.
`tools/puck machines stick-remove bench` makes the key worthless.

## Changing it

    main/main.c      starts the rest
    main/config.c    what tools/puck-stick setup told it (NVS)
    main/wifi.c      the network, joined again for as long as it runs
    main/link.c      the connection to Puck, and doing what it asks
    main/usb_dev.c   the machine on the USB-A port
    main/nanodrop.c  reading a NanoDrop's traffic
    main/wire.c      the Ethernet socket: its chip, and what the stick is on that cable
    main/cable.c     what the cable leads to, worked out from what comes in over it
    main/net.c       TCP connections to the machine there
    main/ask.h       reading what Puck asks
    main/update.c    a new program for the stick, and its trial
    main/Kconfig.projbuild   what is different on another type of board
    main/restart.c   starting again, whatever state the rest is in

What `update` sends is what is in this folder; the version it goes by is in `CMakeLists.txt`.

Tests, on this computer, with no stick, of the same files that run on the board:

- the NanoDrop reading (`nanodrop.c`) against Puck's own, on the same bytes;
- the link (`link.c`) against Puck's real hub, as far as a blank and a sample through the real driver;
- the USB port (`usb_dev.c`) with a machine that is slow, silent, stuck, or unplugged in the middle of it;
- the Ethernet cable (`cable.c`) with one machine on it, two, a router, a switch, and one that comes late;
- the connections over it (`net.c`) with machines that hang up, never read, or never stop;
- those three together (`wire.c`, `cable.c`, `net.c`) on ESP-IDF's own driver, interfaces, lwIP and DHCP server, with every
  use of memory checked: a router put in a machine's place, a link that is slow to come up, Ethernet turned off while
  something is under way;
- updates (`update.c`) with programs that crash, hang, or never reach Puck, and with the power of the stick or of Puck
  going at any moment.

In the place of Espressif's USB library is `test/host/main/host_usb.c`, in that of its boot loader and flash `host_ota.c`,
and in that of `wire.c`, where the Ethernet itself is tested, `test/wire/main/chip.c`: a new version of ESP-IDF or the
library has to be held against those. Each does what the real one does or says where it doesn't; two faults were behind
stand-ins that did less.

    tools/puck-stick build                          # (once: it fetches the USB library, whose headers are needed)
    . tools/idf-env.sh && cd stick/test/host        # builds the stick's code for Linux; needs libbsd-dev (or that package
                                                    # unpacked somewhere: CPATH, LIBRARY_PATH, PKG_CONFIG_PATH)
    idf.py --preview -B ~/.cache/puck-stick/host/build -DSDKCONFIG=$HOME/.cache/puck-stick/host/sdkconfig build
    cd ../wire                                      # the same for its Ethernet
    IDF_COMPONENT_MANAGER=0 idf.py --preview -B ~/.cache/puck-stick/wire/build -DSDKCONFIG=$HOME/.cache/puck-stick/wire/sdkconfig build
    cd ../../.. && server/.venv/bin/python server/tests/run.py --in stick/test

They time a lamp to the millisecond: not beside a build, or another heavy job. What isn't built is skipped.

`wifi.c` and `restart.c` need the board.
