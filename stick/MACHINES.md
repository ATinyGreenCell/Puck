# One stick per machine

A Puck stick is an ESP32-P4-NANO that puts one machine on Puck's network: the machine's own cable goes into the
stick's USB-A port, the stick holds a signed WebSocket to Puck, and Puck's driver for that machine talks to it as if
the machine were plugged into the box. The NanoDrop ND-1000 is the first. The point of this note is that the second,
third and tenth should each be a board, a name and one small file -- not a new design.

## What is already the same for every machine

Of the firmware, these know nothing about any particular machine, and need no change for a new one:

| file | what it does |
|---|---|
| `main/link.c` | the connection to Puck: the challenge, the signed frames, the ops, the device list, the log |
| `main/usb_dev.c` | the USB host: enumerating, claiming, transfers, timed runs, recovering a port, noticing a hang |
| `main/update.c` | a new program over Wi-Fi, on trial, with the one before it kept to fall back to |
| `main/config.c` | its name, its key, the Wi-Fi, and which USB devices it serves |
| `main/wifi.c`, `main/restart.c`, `main/main.c` | the radio, why it last restarted, the tasks |

And on Puck's side: `machines/sticks.py` (the hub and the `StickUsb` transport), `machines/stickware.py` (updates),
`machines/softstick.py` (a stick made of software, for tests), `machines/usb.py` (`Transport`, `LocalUsb`, runs).

A driver is written against `usb.Transport` and nothing else, so the same driver works over a stick, over the box's own
USB, or over the software stick, untouched. `machines/nanodrop.py` is the worked example.

So a new machine of the same sort -- one that speaks raw USB bulk transfers -- already needs only:

1. a board: `tools/puck-stick setup NAME` writes its name, its key and the Wi-Fi over the cable, and
   `tools/puck-stick allow NAME VID:PID` tells it which device to serve (it can be told that later, over Wi-Fi);
2. a driver module in `machines/`, and a machine kind in `machines/__init__.py`;
3. an entry in `machines.json` with `address: stick:NAME`.

Updates already go to any number of sticks by name, each on trial, each with its own fallback.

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

Anything already on the network goes straight into `machines.json` with its own address, and needs no board: the Prusa
over PrusaLink, the OT-2 and the other computers over their own protocols. A stick is for a machine whose only port is
a cable.
