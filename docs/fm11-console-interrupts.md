# FM-11 interrupt-driven console input: investigation notes (2026-11-29)

## Background

Fujitsu Japanese CP/M-86 V1.1 L3.0 boots with both stock ROMs but the CCP
does not accept keys. The ported operating systems use polling and work.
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
FD20..FD22 direction, event bits, latch/acknowledgement and relationship
to the subsystem mailbox require confirmation against the reference
emulator or hardware documentation. Do not assume they are keyboard
registers solely from these observations.

## Verified emulator implementation gap

MainBoard::signalAttention() sets FD04 bit 0. DisplaySubsystem reading
AFE7 invokes this callback. MainBoard::irqLines() previously omitted
attention and break events. The 8088 bus converts rising shared IRQ
lines to 8259 requests; its enum assigns attention to IRQ3 and break
to IRQ1. Verify acknowledgement and successive events. 6809/6309
interrupt routing and FD02 masks require separate confirmation.

The yellow "/// Line error , Closed line ///" is a separate serial
diagnostic. A possible cause is a TX-ready IRQ entering a receive-only
handler; verify actual 8251 status and interrupt mask before changing it.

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
