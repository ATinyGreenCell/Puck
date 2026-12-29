# One stick per machine

A Puck stick is an ESP32-P4-NANO that brings one machine to Puck: the machine's own cable goes into the stick's USB-A
port or its Ethernet socket, the stick holds a signed WebSocket to Puck, and Puck's driver for that machine talks to it
as if the machine were plugged into the box. The NanoDrop ND-1000 is the first. All of them together are the Puck net.
The point of this note is that the second, third and tenth should each be a board, a name and one small file -- not a new
design. `PUCKIFY.md`, at the top of the repository, is that way step by step; this is what it means for the stick.

## What is already the same for every machine

Of the firmware, these know nothing about any particular machine, and need no change for a new one:

| file | what it does |
|---|---|
| `main/link.c` | the connection to Puck: the challenge, the signed frames, the ops, the device list, the log |
| `main/usb_dev.c` | the USB host: enumerating, claiming, transfers, timed runs, recovering a port, noticing a hang |
| `main/wire.c`, `main/cable.c` | the Ethernet socket: what its cable leads to, and an address for a machine that has none |
| `main/net.c` | TCP connections to the machine there, as Puck asks, each with its "last word" if Puck goes |
| `main/update.c` | a new program over Wi-Fi, on trial, with the one before it kept to fall back to |
| `main/config.c` | its name, its key, the Wi-Fi, what Puck's machine is called, which USB devices it serves, and whether it uses its Ethernet |
| `main/wifi.c`, `main/restart.c`, `main/main.c` | the radio, why it last restarted, the tasks |

And on Puck's side: `machines/sticks.py` (the hub, and the transports `StickUsb` and `StickWire`),
`machines/stickware.py` (updates and settings), `machines/softstick.py` (a stick made of software, for tests),
`machines/usb.py` (`Transport`, `LocalUsb`, runs) and `machines/wire.py` (`Wire`, for one that speaks TCP).

A driver is written against `usb.Transport`, or `wire.Wire`, and nothing else, so the same driver works over a stick, over
the box's own USB or the home network, or over the software stick, untouched. `machines/nanodrop.py` is the worked
example for USB, `machines/skeleton.py` for TCP.

So a new machine that speaks raw USB bulk transfers, or TCP, already needs only:

1. a board: `tools/puck-stick new NAME` writes its program, its name, its key and the Wi-Fi over the cable, and
   `tools/puck-stick allow NAME VID:PID`, or `tools/puck-stick ethernet NAME on`, tells it what to serve (both can be
   changed later, over Wi-Fi). Another type of board with an ESP32-P4 is one small file more, `boards/TYPE` (README.md);
2. a driver module in `machines/`, with its name in `kinds.DRIVERS`;
3. `tools/puck machines add ID --kind KIND --called NAME --address stick:NAME`.

Updates go to all of them at once (`tools/puck-stick update --all`): Puck keeps a program for each type of board and gives
each stick its own by itself, on trial, with its own fallback, whenever that stick is there and nobody needs its machine.

## What is still NanoDrop-shaped, and how it should be written instead

Two things in `main/usb_dev.c` are about this one instrument: `is_nanodrop()`, and the lamp. A NanoDrop's xenon lamp is
next to impossible to replace, so the stick guards it whatever Puck does -- it is lit only inside a run that puts it out
again within half a second, nothing is read while it is lit, the instrument is asked after every run and every ten
seconds whether it is out, and one that won't go out is reset and then reported as stuck. `main/nanodrop.c` holds the
rest: which commands are safe to pass on, and how to read the traffic for the log.

That is the right behaviour, but it is written as "the NanoDrop" where it should be written as "this machine's profile".
A profile is one file per machine kind, all of the same shape:

```c
typedef struct {
    uint16_t vid, pid;
    const char *(*refused)(const uint8_t *b, size_t n);   // why a command isn't passed on, NULL for one that is
    void (*out)(void *s, const uint8_t *b, size_t n, char *say, size_t room);   // the traffic, for the log
    bool (*in)(void *s, uint8_t ep, const uint8_t *b, size_t n, char *say, size_t room);
    // A state that must never be left on, if the machine has one (a lamp lit, a lid heated, a pump running):
    struct {
        const char *called;            // "lamp", for Puck's message and the log
        const uint8_t *ask; size_t ask_n;     // what to send to find out...
        uint8_t reply_ep;                      // ...where the answer comes...
        int (*says_on)(const uint8_t *b, size_t n);   // ...and how to read it: 1 on, 0 off, -1 no answer
        const uint8_t *clear; size_t clear_n;  // what puts it right
        bool read_while_on;            // false: nothing may be read from it while it is on
        int most_us, per_hour_us;      // the longest in one go, and in an hour
        bool reset_helps;              // a USB reset has put it right when the order didn't
    } guard;
} machine_profile_t;
```

`usb_dev.c` then holds `const machine_profile_t *profile` instead of asking whether this is a NanoDrop, and its lamp
section becomes the guard section: the same code, reading the profile. A machine with no guarded state leaves
`guard.called` NULL and that section does nothing. The NanoDrop's profile is `main/nanodrop.c` as it stands, plus the
struct.

On Puck's side the stick's `{"type":"lamp",...}` message becomes `{"type":"state","what":"lamp",...}`, with everything
else the same; `sticks.py` keeps it per name, so a driver asks `conn.state("lamp")`.

None of this changes what the stick does. It is a refactor with the existing tests as its proof, and it is what makes
the next machine a file instead of a fork.

## The gap: machines that speak serial

The NanoDrop is a raw-USB device, which is the unusual case. Most bench instruments have a DE-9 on the back, or a
USB socket with an FTDI, CH340, PL2303 or CDC-ACM chip behind it, and speak lines of text at some baud rate. A stick
can't talk to those yet. What it needs:

- the line setting: for CDC-ACM a `SET_LINE_CODING` control request (baud, bits, parity, stop), for FTDI and the rest
  their own vendor requests. The transfers afterwards are the bulk transfers the stick already does;
- one more run step, `("until", ep, b"\r\n", most, timeout_ms)`: read until a terminator. Line-based instruments answer
  a command with a line, and without this every line costs a round trip over Wi-Fi;
- the baud rate in the stick's settings, beside the allow list.

That is contained work, and the profile above is where it belongs (`serial` profiles carry a `line_coding`). It should
be done when the first serial machine is actually in hand, against that machine.

## Machines that need no stick at all

Anything already on the network is enrolled with its own address, and needs no board: the Prusa over PrusaLink, the OT-2
and the other computers over their own protocols. A stick is for a machine whose only port is a USB socket, or one with an
Ethernet socket that the home network doesn't reach, or that shouldn't be on it: one that takes orders from anybody who
connects, or that has to be made safe when Puck goes away.
