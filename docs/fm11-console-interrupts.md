# FM-11 interrupt-driven console input: investigation notes (2026-11-29)

## Background

Fujitsu Japanese CP/M-86 V1.1 L3.0 boots with both stock ROMs but the CCP
did not accept keys before the emulator's SUB EVENT fixes. The user has
now confirmed keyboard input works even with the compatible subsystem ROM.
The ported operating systems use polling and work.
The compatible boot ROM's separate stale mailbox issue (0Bh at FC83h)
was addressed in emulator commit 2e15e05.

## Findings from the previous CP/M.SYS static analysis (provisional)

File offsets reported for CPM.SYS include its 80h-byte header.
The reported interrupt handler at file offset 7557h reads FD04h,
tests attention bit 0, and reads FD20h, FD22h and FD21h. The reported
keyboard FIFO insertion routine is at 75E4h. Reported CS-relative
FIFO fields: 838Ah count, 838Bh read index, 838Ch write index,
838Dh..840Ch data; 6C76h input-present flag.
These addresses are investigation leads, not a hardware specification:
recheck against the original image and trace before implementing drivers.
The direction and handshake are now documented below from the v128-based
emulator changes. Complete event encoding and physical hardware behavior
still require verification. Do not assume these are keyboard-only ports.

## Original emulator implementation gap (now partially resolved)

MainBoard::signalAttention() sets FD04 bit 0. DisplaySubsystem reading
AFE7 invokes this callback. MainBoard::irqLines() previously omitted
attention and break events. The 8088 bus converts rising shared IRQ
lines to 8259 requests; its enum assigns attention to IRQ3 and break
to IRQ1. Verify acknowledgement and successive events. 6809/6309
interrupt routing and FD02 masks require separate confirmation.

The yellow "/// Line error , Closed line ///" is a separate serial
diagnostic. A possible cause is a TX-ready IRQ entering a receive-only
handler; verify actual 8251 status and interrupt mask before changing it.

## SUB EVENT and ATTENTION: reference-derived implementation (2026-11-29)

The reference v128 emulator and subsequent Linux emulator changes establish
the following model. These are emulator implementation findings, not a
claim of independent validation on physical FM-11 hardware.

| Address | CPU / access | Function |
| --- | --- | --- |
| AFF0h..AFF2h | sub / write | Publish three SUB EVENT bytes |
| FD20h..FD22h | main / read | Read corresponding event latches |
| AFE7h | sub / read | Assert ATTENTION and clear acknowledgement |
| FD04h | main / read | Return and clear ATTENTION (bit 0), BREAK (bit 1) |
| FD04h | main / write | Clear ATTENTION, set acknowledgement to 80h |
| AFF3h | sub / read | Return and clear acknowledgement; retry ATTENTION if bit 7 was clear and no ATTENTION is pending or claimed (Linux refinement) |

FD20h..FD22h are not main-side writable RAM: writes are ignored and reads
do not consume data. AFF0h..AFF2h are not DMA registers or readback mirrors.
The event bytes are cleared on display reset. In the Linux emulator they
are atomic byte latches shared between CPU threads, not a hardware FIFO.
Do not assume a coherent multi-byte snapshot without the event handshake.
SUB EVENT is a general event mechanism, not a keyboard-only interface.

The 8088/V20 card maps ATTENTION to PIC IRQ3 and BREAK to IRQ1, using
rising-edge requests. With PIC vector base 08h these are INT 0Bh and
INT 09h respectively. This vector base is configurable.

### Recommended receive sequence for an 8088 driver

1. Install the appropriate interrupt vector and initialize the software
   FIFO before unmasking the PIC input.
2. On interrupt, sample FD04h once (read clears the event latch).
3. If ATTENTION was set, read FD20h..FD22h, interpret the event type
   and flags, and enqueue any valid keyboard data.
4. Acknowledge the subsystem by writing FD04h, then issue the PIC EOI.
5. Restore registers and return from interrupt. Keep CONIN/CONST
   consumers synchronized with the producer; do not block inside the ISR.

This is a driver design sequence to validate, not a drop-in replacement
for the proprietary BIOS. The reported CP/M.SYS handler reads FD20h,
FD22h, FD21h in that order; preserve that order when reproducing its
protocol until the event encoding is fully understood. The FD20h bit 3 / FD21h bit 0 tests are confirmed in the analyzed
Japanese CP/M-86 handler, but do not define every event type.

### Validation and source history

* [66b4829](https://github.com/sueyasu/fm11-emulator/commit/66b4829d0f575020908e8348cbbd13c49781383b):
  route ATTENTION/BREAK to the PIC. User reported build and tests passing.
* [ea83286](https://github.com/sueyasu/fm11-emulator/commit/ea8328635e2c4ddeaea0c7c8e943a6679f2b807a):
  implement SUB EVENT and AFF3 handshake.
* [c43baba](https://github.com/sueyasu/fm11-emulator/commit/c43baba652f0e78c3d70e1303170047f3dcc3382):
  correct four legacy tests to check event-latch direction and behavior.
* User confirmed Japanese CP/M-86 V1.1 L3.0 accepts CCP keyboard input
  even with the compatible subsystem ROM after these changes. The
  earlier subsystem error 0Bh had already been resolved separately.
  This is OS-level confirmation of restored input, not proof of every
  interrupt mode, event bit, or hardware timing detail. A full CTest
  pass after c43baba was not explicitly reported.

### Remaining investigation

* Confirm the remaining keyboard event encodings beyond the ordinary-character
  subset and additional stock ROM command modes. Successful typing
  alone does not establish that every event traverses the intended ISR.
* FD02 bit 7 was reported in the v128 investigation as selecting direct
  main-CPU keyboard input (FD00/FD01) versus sub-CPU delivery. Treat this
  as a separate candidate mechanism; verify polarity, masks, latch and
  acknowledgement from reference source before adopting it.
* Confirm 6809/6309 IRQ/FIRQ masks and delivery, Z80 bus ownership and
  interrupt behavior, and V20 8080-mode behavior separately. Do not
  transplant the 8088 PIC sequence to these CPUs.
* Serial "/// Line error , Closed line ///" remains a separate open
  issue; keyboard recovery does not establish that it has disappeared.
* Test bursts, repeated IRQs, FIFO full/empty, BREAK, reset/warm boot,
  concurrent display commands, polling fallback, and real hardware.

## Driver implementation plan

* NitrOS-9: investigate console driver's polling loop, install an IRQ
  service using the native IRQ dispatch and wake sleeping processes;
  maintain a bounded FIFO and atomic producer/consumer operations.
* CP/M-86: install appropriate IVT/PIC handler, buffer input and make
  CONST/CONIN use the FIFO. Preserve registers, acknowledge source
  before EOI, and avoid sleeping with interrupts disabled.
* CP/M-80: establish which CPU owns the interrupt and shared mailbox
  while Z80 is running (or V20 8080 mode); do not assume the 6809 ISR
  can execute while the Z80 owns the bus. Preserve handoff and WBOOT.
* All: distinguish raw key events from character input, avoid losing
  queued keys or confusing no-key with NUL, handle bursts, BREAK,
  reset and warm boot, retain polling fallback until validated.

See https://github.com/sueyasu/fm11-emulator for implementation and tests.
No proprietary ROM or OS binary is included in these notes.

For this port, the IRQ3 SUB EVENT route is the first candidate for a
native interrupt-driven console. Keep the existing CBIOS CONST/CONIN
interface and serial IOBYTE routing, and test warm boot and PIC masks.

## EXT-3D: confirmed console notification interface (2026-11-29)

The stock display ROM analysis (CDFBh/CE33h/CE3Eh, E3D6h,
E3F8h..E3FFh, CB39h) and the compatible ROM implementation establish
the ordinary-character notification subset:

| Mailbox command FC82h | Argument | Effect |
| --- | --- | --- |
| 0Ch | FC83h high byte, FC84h low byte | Replace console flag word |
| 0Eh | FC83h = 0Ch | Clear flag 12; polling mode |
| 0Fh | FC83h = 0Ch | Set flag 12; asynchronous mode |

Flag 12 is mask 1000h (bit 4 of the high byte), not mask 000Ch.
Use the single-bit commands to preserve other console flags, including
cursor enable (bit 0). Follow normal mailbox HALT/release/READY
protocol and check FC80h for the command result.

For ordinary characters the compatible ROM publishes FD20h=08h,
FD21h=00h, FD22h=character, asserts ATTENTION by reading AFE7h,
and holds that payload until main-side FD04h write acknowledgement.
The stock Japanese CP/M-86 handler tests FD20h bit 3 and rejects
FD21h bit 0 set; this does not define every other event encoding.
Read FD04h once in the ISR, then FD20h, FD22h, FD21h, and acknowledge
FD04h even for an unhandled ATTENTION event. Preserve BREAK and
other sources in the shared interrupt dispatcher.

The compatible firmware uses a 63-entry sub-CPU raw FIFO filled by
FIRQ, with foreground event delivery. It drops extended/PF events in
asynchronous ordinary-character mode; do not infer full key support.
Do not use 29h/2Dh to consume the same FIFO concurrently with event
delivery. In polling mode 29h returns FC83h=character, FC84h=01h
or 8000h if empty; 2Dh returns raw flags/code or 8000h if empty.
ASCII NUL is not an empty result. Drain/ack outstanding events before
disabling notification, then resume polling; queued events and keys
arriving during a mode transition need explicit driver policy.
In particular the current compatible service checks flag 12 before
consuming AFF3 ACK; mode changes with an outstanding event are not
covered by the existing regression. Do not assume seamless switching.

The Linux emulator inhibits AFF3 retry between a main-side FD04h read
which claims ATTENTION and its write ACK, preventing an extra PIC edge
in the Japanese CP/M-86 ISR. This is an emulator synchronization
refinement, not a verified physical-hardware rule.

EXT-3C coverage is already present in compatible_display.cpp and
registered for both MC6809 and native HD6309 ROMs: flag 12 set/clear,
FD20h..FD22h, stable payload until ACK, next event, no extra pending
event after final ACK, polling fallback, and 0Ch flag-word selection.
The user confirmed Japanese CP/M-86 keyboard input, full-width banner
and cursor, and CP/M-80 boot with compatible ROMs. FM Calc startup
colors were also confirmed. These are reported integration results,
not an assertion that all CTests or physical hardware have passed.
The ported OS drivers themselves remain polling-based; this document
does not change their implementation.

Reference: [compatible ROM source and regression](https://github.com/sueyasu/fm11-emulator/tree/main/roms/compatible),
[compatible_display.cpp](https://github.com/sueyasu/fm11-emulator/blob/main/tests/compatible_display.cpp),
[DISPLAY.md](https://github.com/sueyasu/fm11-emulator/blob/main/roms/compatible/DISPLAY.md).

### CP/M-86 implementation checklist

The native 8088/V20 CBIOS can use the IRQ3 SUB EVENT route as its
first candidate. Install the IVT entry (PIC base + 3), initialize a
bounded FIFO and clear/ack stale events before unmasking IRQ3 and
setting flag 12. Preserve registers and interrupt masks; acknowledge
FD04h before issuing PIC EOI. CONST tests the software FIFO without
consuming it; CONIN consumes it with atomic producer/consumer access.
Keep existing IOBYTE selection and USART paths independent; avoid
blocking in ISR or waiting with interrupts disabled. Validate cold
and warm boot, mask restoration, BREAK, serial/console coexistence,
pending events on mode changes and overflow before making IRQ mode
the default. The proprietary Japanese CP/M-86 ISR is evidence for the
interface, not code to copy into this CBIOS.

## OPT-4A implementation

Normal CBIOS builds install IRQ3 at INT 0Bh, using the boot ROM's PIC
base 08h. The handler acknowledges SUB EVENT before specific EOI and
queues up to 31 cooked bytes in BIOS_WORK+256. The first 256 bytes
of BIOS_WORK are the shared disk DMA scratch buffer; 35 bytes hold
FIFO/state and 221 bytes remain below the cold-start stack top.
The resident binary and fixed API offsets were unchanged by OPT-4A
(the TPA start later moved to 0840h when REF86-1 reserved the 1 KiB
disk workspace below it). CONST does not consume a guest character;
CRT CONIN waits using CLI, an empty recheck, STI/HLT, and restores FLAGS.
UC1 still polls USART status; TTY/BAT retain the serial implementation.
Notification is enabled at cold boot, including serial-default builds,
and remains enabled during IOBYTE changes and WBOOT. No simultaneous
INKEY2 polling is performed in notification mode; if enabling
notification fails, input falls back to INKEY2 polling at runtime.
The former polling-only compatibility build (CONSOLE_IRQ=0) has been
removed.
Native cooked cursor codes 1Eh/1Fh/1Dh/1Ch are translated to ANSI arrows;
literal control characters with those codes cannot be distinguished.
Extended PF events are acknowledged but ignored. BREAK on FD04 is not
a separate enabled input path. Actual ROM behavior, interrupt latency,
stack depth and CPU usage require runtime verification.
