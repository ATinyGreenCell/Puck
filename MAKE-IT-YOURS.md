# Make it yours

*When a maker stops supporting an instrument, the hardware still works; only the software that knew how to talk to it is gone. This is how to replace that software with your own, using a cheap bridge board and a capable model, and depend on the vendor for nothing.*

> ### ⚠️ Read this first: disclaimer and no affiliation
>
> This is an independent, community right-to-repair project. It is not affiliated with, authorized by, endorsed by, sponsored by, or connected to Thermo Fisher Scientific Inc., Applied Biosystems, or any instrument manufacturer. Product names, model names, and trademarks (including *SimpliAmp*, *Applied Biosystems*, and *Thermo Fisher*) belong to their respective owners and appear here only to identify hardware for interoperability. Compatibility is not endorsement.
>
> Everything here is provided "as is", with no warranty of any kind, express or implied. You do all of it at your own risk, on equipment you own. To the fullest extent permitted by law, the authors and contributors accept no liability for any damage to equipment, loss or corruption of data or samples, personal injury, fire, downtime, regulatory consequence, or any other loss arising from following, or failing to follow, anything on this page. You are solely responsible for ensuring that what you do complies with the laws, regulations, warranties, and agreements that apply to you. By following this guide you accept these terms and assume that risk.
>
> This work will almost certainly void any remaining warranty or support contract. An instrument running community software is no longer a validated or certified device: do not use it for clinical, diagnostic, forensic, or any regulated purpose.
>
> This guide has one purpose: keeping equipment you own working and interoperable after its maker has moved on. Even so, interoperating with or reverse-engineering equipment and its software can be constrained by law, including anti-circumvention rules such as DMCA §1201 in the United States, warranty terms, and contracts or EULAs, and these rules vary by country. Do it only on an instrument you own outright, or one you are expressly authorized to modify. This document is not legal advice. Before you start, be sure your plans are lawful where you live; if the stakes are real, ask a qualified lawyer.
>
> We publish no manufacturer firmware, software, passwords, or keys, and no tool whose purpose is to defeat an instrument's protections. This project contains none of that, and neither should anything you share. Keep your instrument's credentials private; see [What we don't publish](#what-we-dont-publish).

---

## Why this exists

A lab instrument can outlive the software that runs it. The maker ships a new model, moves the useful features behind a login, or simply stops updating the old desktop app until one day it won't install on a current operating system. The hardware on your bench is still perfect. It still heats, spins, reads, pipettes. Only the mind that knew how to talk to it has been switched off.

You own the hardware. This page is about owning the rest: giving the instrument a new mind that answers to you, one you can read, change, and keep running for as long as the metal lasts.

This is the *why* and the *how far*. For the step-by-step of bringing one machine under Puck, see **[PUCKIFY.md](PUCKIFY.md)**.

## What you end up with

Three small things sit beside the instrument:

- a **bridge**: an inexpensive ESP32-P4 board that speaks the instrument's wire protocol and carries it onto your network, changing nothing inside it;
- a **brain**: a capable language model, a frontier model in the cloud or a smaller one local on an NPU box, that turns what you say ("run a colony PCR, 30 cycles") into the commands the instrument expects, and watches it so you don't have to;
- the **glue**: [Puck](README.md), which holds the driver, the safety rules, the dashboard, and the voice, and ties the brain to the bridge.

```
   you ──speak / tap──►  Puck  ──►  model    (what you mean  →  the instrument's own commands)
                          │    ──►  driver   (a fixed, allow-listed set of commands, nothing else)
                          ▼
                 ESP32-P4 bridge  ──the instrument's wire protocol──►  the instrument
                          ▲
                    your network
```

From there you can go as far as you want: from reading and driving the instrument, to replacing its touchscreen app, to replacing its firmware with software you wrote.

## The method, one rung at a time

**1. Watch; touch nothing.** Put the bridge in line and listen. Learn what the instrument says at power-up, which ports answer, and what it volunteers. Change nothing until you understand it.

**2. Learn its language.** Many lab instruments are kinder than they look: they speak a documented command language, often SCPI, and will describe their own commands if asked. Capture that command tree and keep it. It is the map for everything that follows.

**3. Understand how it lets you in, and keep your key to yourself.** Most instruments won't hand control to anyone on the wire. Some want a password; many use a challenge-and-response handshake, where the instrument sends a random number and you reply with a value computed from a shared secret, proving you know the secret without ever sending it. Find out what your instrument expects, and what the secret is for your unit, from its manual, its built-in help, its service notes, or careful observation. Two rules protect you:
   - **The secret is a credential, not code.** It usually depends on the individual unit, often tied to its serial number. Treat it like any password: keep it in one place, outside your source, and never commit it to a repository or paste it into a shared document or a log. Puck keeps each instrument's secret in a single file on its box. Nothing in this project, not the driver, not the tests, not this page, contains one.
   - **Don't republish the maker's scheme.** Authenticating to your own instrument is one thing. Handing the world a manufacturer's keys, or how they are made, is another, and it is where interoperability starts to look like something a court might treat differently. Keep your findings to what runs your own machine.

**4. Put it behind an allow-list.** Write the driver so that only a fixed, named set of commands can reach the instrument. The dangerous ones (writing firmware, flashing a board, rebooting, overwriting the filesystem) are refused before a byte leaves, by construction rather than by remembering to be careful. Puck's driver works this way: a frozen set of allowed commands, and a test that names each forbidden one and checks the gate turns it away.

**5. Mirror it before you change anything.** The first thing worth building is a read-only backup. While the instrument sits idle, pull a complete copy of its filesystem, configuration, and per-board firmware, and keep it somewhere private. If you ever mean to replace the instrument's own software, this image is your way back. Pull it at the lowest access level that works, never while a run is going, and store it where it cannot leak: a configuration dump can itself hold the instrument's secret.

**6. Bridge it onto your network with an ESP32-P4.** A small board beside the instrument takes its serial, USB, or Ethernet and passes the bytes to Puck over Wi-Fi. The board interprets nothing and changes nothing. It is a wire, not a brain, so the instrument is never modified to get it on the network. One design serves many boards, updated together over the air. [PUCKIFY.md](PUCKIFY.md) has the practical setup.

**7. Give it words.** With a driver in place, the model maps intent onto the instrument's command language, reads its state, and tells you what is happening: a buzz on your watch when a run finishes, a plain answer when you ask how it is doing. Everything Puck already has (a dashboard tab, voice, alerts) arrives the moment the driver exists.

**8. Make the software yours (advanced, and only after a mirror).** If the instrument's brain is a small computer, and many are, often an embedded-Linux board, you can go past driving it and replace the program it runs with your own. This is modification of your own equipment, for interoperability and continued use; do it only on an instrument you own, and only where that is lawful for you. Go a rung at a time, safest first, and never skip the mirror:
   1. **Mirror** (step 5). Hold the original, so every step below is reversible.
   2. **Read the image offline.** Learn how it boots, what launches the screen, and how the brain talks to the parts that move and heat.
   3. **Write your own frontend:** a new touchscreen app or dashboard that launches the way the original did and talks to the existing low-level controller. Nothing dangerous changes here, and this is where *yours* becomes visible. **[PuckOS](puckos/README.md)** is one to begin with: an instrument's own program, for a thermal cycler first, that you can try in a browser before it goes anywhere near a machine.
   4. **Write your own control software** on the instrument's own operating system. Still reversible from the mirror. (PuckOS has a run engine and a guard of its own for this rung. Neither has heated a real block yet.)
   5. **Reflash a subordinate board** only if you must change low-level behaviour, and only where that board has a recoverable bootloader. This board moves and heats; read Safety first.
   6. **Replace the main brain's operating system last, and never blind.** A bad write here can stop the instrument coming back on the network, after which only physical access (a recovery port, a serial console, a re-imaged card) will bring it home. Don't do this one remotely, or without a tested way back.

## Safety: read before anything heats

This kind of instrument moves, heats, and holds temperatures that burn. A thermal cycler's lid runs near 105 °C; its block swings from near-freezing to near-boiling.

- **Never remove or bypass a hardware safety cut-out.** The over-temperature, over-current, and lid interlocks the original firmware relies on are the last line between a bug and a fire. Keep them in hardware. Don't fold them into software you are still testing.
- **Test cold.** Exercise new control software with the heaters disconnected or disabled until you trust it. A stuck "heat on" is how a block melts or a fire starts.
- **Mind your samples and your biosafety.** A wrong protocol ruins an experiment; the wrong material run the wrong way is a containment question, not just a data one.
- **Keep a human in the loop.** Agentic control is wonderful for "tell me when it's done" and a poor excuse for leaving something that heats alone on trust.

## Legal and ethical

- **Own it.** Do this only on equipment you own outright, or are expressly authorized to modify. Not on leased, shared, or institutional instruments without written permission.
- **Interoperability, not piracy.** The goal is to make your own instrument work again. Don't redistribute the maker's firmware or software, don't publish their secrets, and don't build a tool to break into a machine.
- **Don't reach into anyone else's machine.** None of this is for taking over instruments you don't own.
- **It varies, and this isn't legal advice.** See the disclaimer at the top, and ask a lawyer if the stakes are real.

## A worked example: an Applied Biosystems SimpliAmp

Puck drives a real one, and it follows the method above exactly:

- a small ESP32-P4 bridge sits beside the cycler and puts it on the home network over a short Ethernet cable, leaving the cycler itself untouched;
- the cycler speaks a self-documenting SCPI command tree over an encrypted connection, and lets a caller in with a challenge-and-response login whose secret lives only on Puck's box, never in this repository;
- the driver (`server/src/puck_server/machines/simpliamp.py`) sends only an allow-listed set of commands. A test (`test_the_driver_cannot_send_a_firmware_or_filesystem_write`) names every flash, write, and reboot command the instrument would accept at a high enough login, and proves the gate refuses each one;
- a read-only mirror tool can pull a full image of the cycler before any deeper work, held privately;
- Puck watches a run and buzzes your watch when it finishes, the same way it watches the printers.

The cycler's brain turns out to be a small embedded-Linux board whose software is a filesystem of named parts, the touchscreen app among them. That is what makes the ladder real for this machine: a frontend of our own, and then control software of our own, are within reach. The frontend is written, as [PuckOS](puckos/README.md), and runs on a simulated block and beside a stand-in for the cycler's controller. It has not run on the instrument itself yet: the mirror comes first. The lowest-level firmware is reachable too, but it is the last rung, done with a physical way back and never over the wire.

## What we don't publish

By design this project contains none of the following, and neither should anything you share:

- a manufacturer's keys, passwords, or authentication secrets;
- a manufacturer's firmware or software, in whole or in part;
- an instrument's serial number or any per-unit credential;
- a tool whose main purpose is to defeat an instrument's access protection;
- anything that would let a stranger take over someone else's instrument.

The point is to free *your* instrument, not to hand the world a skeleton key.

---

*Part of the [Puck](README.md) project. Corrections, and other reclaimed instruments, welcome.*
