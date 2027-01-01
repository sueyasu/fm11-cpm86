; FM-11 CP/M-86 v1.1 experimental CBIOS.
; Resident core ABI and vector layout originate from sueyasu/pc98_cpm86.
; A:..D: 2D, E:..H: 2HD, I: whole MDC HDD, 128-byte records.
; IPL/cold-boot and file-level operation are verified in the
; fm11-emulator; real hardware verification is still pending.
cpu 8086
bits 16
%ifndef CBIOS_EMBEDDED
org 0x2500
%endif
bios_start:

SER_DATA     equ 0xFD06
SER_STATUS   equ 0xFD07
SER_RX_READY equ 0x02
SER_TX_READY equ 0x01
BIOS_SIZE    equ 0x1900
%ifndef BOOT_DRIVE
%define BOOT_DRIVE 0             ; Media base: 2D=0, 2HD=4, HDD=8
%endif
; The boot-time default IOBYTE selects the initial console; after boot,
; STAT CON:=TTY:/CRT:/UC1: can change it without rebuilding the BIOS.
; CBIOS_SELFTEST still defaults to serial for diagnostic compatibility.
%ifndef CONSOLE_LOCAL
%ifdef CBIOS_SELFTEST
%define CONSOLE_LOCAL 0
%else
%define CONSOLE_LOCAL 1
%endif
%endif
BIOS_WORK    equ 0x3E00
BIOS_STACK   equ BIOS_WORK+0x0200 ; 0400h:4000h ends below disk workspace
DISK_WORK_BASE equ BIOS_STACK    ; 0400h:4000h = physical 08000h
DISK_WORK_SIZE equ 0x0880       ; disk tables and 1 KiB DMA buffer
DISK_WORK_PARAS equ DISK_WORK_SIZE/16
TPA_START_SEG equ 0x0800+DISK_WORK_PARAS
; 3E00..3EFF reserved scratch; 3F00..3F22 IRQ FIFO/state;
; 3F23..3FFF available for the cold-start stack (221 bytes).
BDOS_INT     equ 0x00E0
BDOS_OFFSET  equ 0x0B06

; CP/M-86 BIOS jump vector: same ordering as the PC-98 reference.
    jmp strict near INIT
    jmp strict near WBOOT
    jmp strict near CONST
    jmp strict near CONIN
    jmp strict near CONOUT
    jmp strict near LISTOUT
    jmp strict near PUNCH
    jmp strict near READER
    jmp strict near HOME
    jmp strict near SELDSK
    jmp strict near SETTRK
    jmp strict near SETSEC
    jmp strict near SETDMA
    jmp strict near READ
    jmp strict near WRITE
    jmp strict near LISTST
    jmp strict near SECTRAN
    jmp strict near SETDMAB
    jmp strict near GETSEGT
    jmp strict near GETIOBF
    jmp strict near SETIOBF

    times 15 db 0
    dw 0                  ; compatibility PFK table (not yet implemented)
    dw cur_disk
    dw 0                  ; serial compatibility vector
    db 0x10, 0x33
    dw 0                  ; fixed disk sector memory compatibility
    dw 0                  ; CRT mode compatibility

INIT:
    cli
    mov ax,cs
    mov ss,ax
    mov sp,BIOS_STACK
    mov ds,ax
    mov es,ax
    cld
    push ds
    xor ax,ax
    mov ds,ax
    mov word [BDOS_INT*4],BDOS_OFFSET
    mov ax,cs
    mov word [BDOS_INT*4+2],ax
    pop ds
    ; The IPL has already configured USART0. Do NOT reinitialize it:
    ; on the original emulator a command write that drops DTR (bit 1)
    ; calls CNamedPipe::DoClose() and disconnects the active terminal.
    ; In particular the old 00h/40h reset sequence is unsafe here.
    ; Leave MODE, CMD and DTR untouched throughout the CBIOS handoff.
    mov word [cur_track],0
    mov byte [cache_valid],0
    mov word [cur_sector],0
    mov word [dma_off],0x0080
    mov [dma_seg],cs
    ; Console field of the CP/M-86 IOBYTE (bits 1:0):
    ; 00 TTY (USART0), 01 CRT (local), 10 BAT (TTY fallback),
    ; 11 UC1 (local+serial input, mirrored CRT+TTY output).
%if CONSOLE_LOCAL
    mov byte [iobyte],1
%else
    mov byte [iobyte],0
%endif
    ; Before giving BDOS the memory region table, detect installed RAM.
    ; Keep 0400h:0000h-3FFFh resident and all probing side-effect-free.
    call init_mrt
    call init_disk_work         ; reserve low workspace before publishing MRT
    call cache_init             ; reserve two 8 KiB windows above TPA
    ; Preserve the existing on-disk BOOT_DRIVE patch offset in both builds.
    times 3 nop

    ; Match the CP/M-86 v1.1 cold-start ABI from pc98_cpm86:
    ; BDOS CURDRV resides at offset 24B7h in the common system segment.
    ; The CCP cold entry also expects the boot drive in CL.
    ; FORMAT /S patches the media base in this exact legacy signature.
    mov cx,BOOT_DRIVE
    mov byte [cur_disk],cl
    mov byte [0x24b7],cl
    ; Resolve the physical floppy unit at runtime. The media base is
    ; patchable on disk; do not specialize this branch at assembly time.
    call resolve_boot_drive
%if CONSOLE_LOCAL
    ; Initialize the native local 80x25 screen for the cold CCP prompt.
    mov byte [local_key_valid],0
    mov byte [local_seq_count],0
    mov byte [ansi_state],0
    mov byte [ansi_row],1
    mov byte [ansi_col],1
    mov byte [ansi_attr],7
    mov al,0x16            ; native clear all
    call local_putc
    mov al,0x0b            ; native home
    call local_putc
%endif
    call local_irq_init
    call serial_irq_init
    sti
    call print_startup
    ; Restore the CCP cold-entry drive after console output.
    xor cx,cx
    mov cl,[cur_disk]
%ifdef CBIOS_SELFTEST
    jmp selftest_entry   ; diagnostic build: never enter CCP/BDOS
%else
    jmp 0x0000           ; CCP cold entry in resident segment
%endif

WBOOT:
    ; Use the same public cache synchronization service as direct-I/O
    ; utilities. It saves/restores the caller's DS and returns CF.
    call CACHE_SYNC
    jc .sync_failed
    jmp 0x0006           ; provisional: disk reload not implemented
.sync_failed:
    ; WBOOT has no status return; never claim a successful warm boot
    ; while dirty sectors could not be committed.
    push cs
    pop ds
    cld
    mov byte [ansi_state],0   ; discard any incomplete escape sequence
    mov si,wboot_sync_error_msg
    call console_puts        ; use the current IOBYTE console routing
    cli
.halt:
    hlt
    jmp .halt

CONST:
    ; Preserve AH, DX and all non-result registers.
    ; The IOBYTE CON field is bits 1:0; BAT (10b) uses TTY.
    push bx
    mov bh,ah
    mov al,[iobyte]
    and al,3
    cmp al,1                 ; CRT
    je .local
    cmp al,3                 ; UC1: either input makes console ready
    je .shared
.serial:
    call serial_const
    jmp short .done
.local:
    call local_const
    jmp short .done
.shared:
    ; Both readiness checks leave buffered input available for CONIN.
    call local_const
    or al,al
    jnz .done
    jmp short .serial
.done:
    mov ah,bh
    pop bx
    ret

CONIN:
    ; TTY/BAT read the USART0 FIFO, CRT reads local; UC1 checks both.
    push bx
    mov bh,ah
    mov al,[iobyte]
    and al,3
    cmp al,1
    je .local
    cmp al,3
    je .shared
.serial_wait:
    call serial_const
    or al,al
    jnz .serial_read
    call serial_idle
    jmp short .serial_wait
.local:
    call local_conin
    jmp short .done
.shared:
    ; Do not call blocking local_conin until a local key is buffered.
    ; Alternate preference only when both sources are ready.
.shared_wait:
    call local_const
    mov bl,al               ; FFh if a local byte is buffered
    call serial_const
    or al,al
    jz .no_serial
    test bl,bl
    jz .shared_serial
    cmp byte [uc1_next],0
    jne .shared_serial
.shared_local:
    mov byte [uc1_next],1   ; prefer serial next time
    call local_conin
    jmp short .done
.no_serial:
    test bl,bl
    jnz .shared_local
    call serial_idle
    jmp short .shared_wait
.shared_serial:
    mov byte [uc1_next],0   ; prefer local next time
.serial_read:
    call serial_get
.done:
    mov ah,bh
    pop bx
    ret

CONOUT:
    ; CONOUT uses CL as in the CP/M-86 CBIOS ABI.
    ; UC1 mirrors output; a stalled/absent serial port must not stall CRT.
    push ax
    mov al,[iobyte]
    and al,3
    cmp al,1
    je .local
    cmp al,3
    je .mirror
    mov al,cl
    call serial_putc         ; TTY or BAT fallback
    jmp short .done
.local:
    mov al,cl
    call local_putc
    jmp short .done
.mirror:
    mov al,cl
    call local_putc
    mov al,cl
    call serial_putc_mirror
.done:
    pop ax
    ret

LISTOUT:
PUNCH:
    mov al,cl
    call serial_putc        ; printer/auxiliary channel remains USART0
    ret

READER:
    jmp CONIN

LISTST:
    mov al,0xFF
    ret

; USART0 receive IRQ: FD02 bit 2 -> 8259 IRQ4 (INT 0Ch).
; FD02 is write-only. CBIOS owns the mask and uses no other FD02
; sources; local keyboard ATTENTION (IRQ3) is independently routed.
; Keep TX masked and preserve the USART MODE/CMD/DTR from the IPL.
serial_irq_init:
    push ax
    push dx
    push ds
    xor ax,ax
    mov ds,ax
    mov word [0x0c*4],serial_irq_handler
    mov [0x0c*4+2],cs
    pop ds
    mov word [serial_head],ax
    mov dx,0xfd02
    mov al,0x04
    out dx,al
    in al,1
    and al,0xef
    out 1,al
    pop dx
    pop ax
    ret

; IRQ4 can arrive with arbitrary DS and DF. Never touch the display
; mailbox, disk/PTM timers or BDOS. Drain RXRDY before specific EOI,
; including bytes that arrive while the interrupt is in service.
serial_irq_handler:
    push ax
    push ds
    push cs
    pop ds
    call serial_rx_fill
    mov al,0x64
    out 0,al
    pop ds
    pop ax
    iret

; DS=CS, IF=0. Producer shared by ISR and compatibility fallback.
; Preserve AX/BX/DX. A full ring drops newest, never unread bytes.
; Continue reading the UART even when full to deassert RXRDY/IRQ4.
serial_rx_fill:
    push ax
    push bx
    push dx
    mov dx,SER_STATUS
.next:
    in al,dx
    test al,SER_RX_READY
    jz .done
    dec dx
    in al,dx
    inc dx
    xor bx,bx
    mov bl,[serial_head]
    mov ah,bl
    inc ah
    cmp ah,[serial_tail]
    je .next
    mov [serial_fifo+bx],al
    mov [serial_head],ah
    jmp short .next
.done:
    pop dx
    pop bx
    pop ax
    ret

; Non-consuming status. If empty, opportunistically collect a pending
; byte with IRQs excluded (older emulators or callers with IF clear).
; Normally the ISR has already queued incoming bytes.
serial_const:
    mov al,[serial_tail]
    cmp al,[serial_head]
    jne .ready
    pushf
    cli
    call serial_rx_fill
    popf
    mov al,[serial_tail]
    cmp al,[serial_head]
    jne .ready
    mov al,0
    ret
.ready:
    mov al,0xff
    ret

; Single foreground consumer; producer never overwrites unread data.
; Called only after serial_const returned ready. Preserve BX and AH.
serial_get:
    push bx
    xor bx,bx
    mov bl,[serial_tail]
    mov al,[serial_fifo+bx]
    inc bl
    mov [serial_tail],bl
    pop bx
    ret

; Same IF-preserving wait/idle hint as the local keyboard path.
; Avoid HLT dependencies on legacy emulators; allow pending IRQs
; even if CP/M enters CONIN with IF clear.
serial_idle:
    pushf
    sti
    nop
    db 0x87,0xdb,0x87,0xd2
    popf
    ret

; 255 usable bytes; 8-bit indices wrap naturally. In the resident
; image so the DMA buffer, cold stack, DPH workspace and TPA stay put.
serial_head db 0
serial_tail db 0
serial_fifo: times 256 db 0

serial_putc:
    push dx
    push ax
    mov dx,SER_STATUS
.wait:
    in al,dx
    test al,SER_TX_READY
    jz .wait
    pop ax
    mov dx,SER_DATA
    out dx,al
    pop dx
    ret

; Best-effort serial output for mirrored UC1 (no unbounded wait).
; Preserves all registers and skips serial output if TXRDY never appears.
serial_putc_mirror:
    push ax
    push dx
    mov ah,al
    mov dx,SER_STATUS
    in al,dx
    test al,SER_TX_READY
    jnz .ready
    call sub_timer_start        ; shared 0.5-second PTM deadline
.wait:
    in al,dx
    test al,SER_TX_READY
    jnz .ready
    call disk_timer_pending
    jz .wait
    jmp short .done
.ready:
    dec dx                     ; SER_STATUS -> SER_DATA
    mov al,ah
    out dx,al
.done:
    pop dx
    pop ax
    ret

HOME:
    mov word [cur_track],0
    ret

SELDSK:
    ; CL=0..7: A:..D: 2D units 0..3; E:..H: 2HD units 0..3.
    ; DL bit 0 = 0 on first login, 1 if previously logged in.
    xor bx,bx
    cmp cl,9
    jae .absent
    cmp cl,8
    jne .table
    push cx
    call hdd_sense
    pop cx
    jc .absent
.table:
    xor ch,ch
    mov bx,cx
    shl bx,1
    mov bx,[dph_table+bx]
    mov [cur_disk],cl
    ; Preserve dirty data before treating a first login as a media change.
    ; An unsuccessful flush must not silently discard cached writes.
    test dl,1
    jnz .absent
    push bx
    call cache_flush_all
    pop bx
    jc .flush_failed
    call cache_invalidate
    jmp .absent
.flush_failed:
    xor bx,bx             ; report failure to select the drive
.absent:
    ret

SETTRK:
    mov [cur_track],cx
    ret

SETSEC:
    mov [cur_sector],cx
    ret

SETDMA:
    mov [dma_off],cx
    ret

SETDMAB:
    mov [dma_seg],cx
    ret

; CP/M-86 128-byte record I/O, shared by all 2D/2HD/HDD drives.
; Two 8 KiB windows hold lazy-filled 256-byte sectors from two
; different tracks; dirty physical sectors are written back on
; eviction, first-login, WBOOT and directory WRITE (CL=1).
READ:
%ifdef CBIOS_SELFTEST
    mov byte [cs:st_rw_entry],1 ; proves the direct CALL reached READ
%endif
    xor ah,ah               ; read
    jmp short rw_2d
WRITE:
    mov ah,1                ; write
rw_2d:
%ifdef CBIOS_SELFTEST
    mov byte [cs:st_rw_entry],2 ; proves JMP reached common entry
%endif
    push bx
    push cx
    push dx
    push si
    push di
    push bp
    push ds
    push es
    mov bp,ax               ; preserve read/write flag in AH
    push cs
    pop ds                  ; BIOS variables and bounce buffer use CS
    push cs
    pop es
    mov [cache_write_type],cl    ; CP/M-86 WRITE type in CL (1=directory)
%ifdef CBIOS_SELFTEST
    mov byte [cs:st_rw_entry],3 ; segment setup/prologue completed
    mov [cs:st_rw_ds],ds
%endif

    mov bx,[cur_track]
    cmp byte [cur_disk],8
    je .hdd_track
    ja .invalid
    cmp byte [cur_disk],4
    jb .check_2d_track
    cmp bx,154              ; 2HD: 77 cylinders * 2 side-tracks
    jmp .track_checked
.check_2d_track:
    cmp bx,80               ; 2D: 40 cylinders * 2 side-tracks
    jmp .track_checked
.hdd_track:
    cmp bx,[hdd_total_tracks]
.track_checked:
%ifdef CBIOS_SELFTEST
    ; Diagnostic only. PUSHF/POP memory preserve CMP FLAGS for JAE;
    ; report whether the actual instruction sees the expected BX/CF/ZF.
    mov [st_rw_track_bx],bx
    pushf
    pop word [st_rw_track_flags]
    mov byte [st_rw_path],1
%endif
    jae .invalid
    mov bx,[cur_sector]
    cmp byte [cur_disk],8
    je .hdd_sector
    cmp byte [cur_disk],4
    jb .check_2d_sector
    cmp bx,64               ; 2HD: 8 * 8 logical records
    jmp .sector_checked
.check_2d_sector:
    cmp bx,32               ; 2D: 16 * 2 logical records
    jmp .sector_checked
.hdd_sector:
    cmp bx,64
.sector_checked:
    jae .invalid
    mov bx,[dma_off]
    cmp bx,0xff80           ; prevent a 128-byte segment wrap
    ja .invalid
    jmp .valid
.invalid:
%ifdef CBIOS_SELFTEST
    mov byte [st_rw_path],2      ; input rejected before disk access
%endif
    jmp .error
.valid:
%ifdef CBIOS_SELFTEST
    mov byte [st_rw_path],3      ; input accepted; disk access follows
%endif
    ; Directory metadata must never precede dirty file data on disk.
    test bp,0x0100
    jz .load
    call fdc_check_write
    jc .error
    cmp byte [cache_write_type],1
    jne .load
    call cache_flush_all
    jc .error
.load:
    call cache_ensure
    jc .error
    ; The record's byte offset inside the cached track is sector*128.
    mov bx,[cur_sector]
    mov cl,7
    shl bx,cl
    mov si,[cache_slot]
    shl si,1
    mov ax,[cache_segments+si]
    cld
    test bp,0x0100
    jnz .write_record

    ; READ: track cache -> caller's 128-byte DMA record.
    mov ds,ax
    mov si,bx
    mov di,[cs:dma_off]        ; DS now points to cache, not BIOS
    mov ax,[cs:dma_seg]
    mov es,ax
    mov cx,64
    rep movsw
    push cs
    pop ds
    jmp .success

.write_record:
    ; WRITE: caller DMA -> selected record of the 8 KiB track buffer.
    mov es,ax
    mov di,bx
    mov si,[dma_off]
    mov ax,[dma_seg]
    mov ds,ax
    mov cx,64
    rep movsw
    push cs
    pop ds
    call cache_mark_dirty
    cmp byte [cache_write_type],1
    jne .success
    ; Directory WRITE is the transaction commit point: write all
    ; file data first (above), then the updated directory sector.
    call cache_flush_all
    jc .error
.success:
    xor ax,ax               ; CP/M-86 success: clear full AX, not only AL.
    jmp short .done
.error:
    mov ax,1                ; CP/M-86 disk error: clear AH as well.
.done:
%ifdef CBIOS_SELFTEST
    mov [st_rw_done_ax],ax       ; status before saved registers are restored
%endif
    pop es
    pop ds
    pop bp
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    ret

SECTRAN:
    mov bx,cx             ; identity translation
    ret

GETSEGT:
    mov bx,mrt
    ret

; Initialize CP/M-86 Memory Region Table for the installed FM-11 RAM.
;
; FM-11 emulator RAM mirrors at its installed-capacity boundary.  The
; 8088 has a 20-bit physical address space and a ROM overlay at FF000h.
; Probe every 8 KiB boundary from 64 KiB through 1016 KiB; all supported
; RAM sizes are at least 128 KiB and divisible by 8 KiB.
;
; Use an anchor at physical 0000:0500, below the loaded CP/M resident,
; rather than a late CBIOS variable: the highest probe at physical
; FE500h must stay below the FF000h ROM overlay without 20-bit wrap.
; Every candidate, starting at physical 10500h, lies in TPA RAM.
; Test two independent byte patterns (55h, AAh) and reject any
; candidate that fails either readback or changes the resident anchor.
; Restore the byte at both addresses even if the probe aliases RAM,
; with DS/ES and all caller-visible registers preserved.
;
; Before reserving disk work and cache, the MRT length is measured
; from segment 0800h to installed RAM's boundary (FF000h for 1 MiB).
RAM_PROBE_OFF equ 0x0500
init_mrt:
    push ax
    push bx
    push cx
    push dx
    push ds
    push es
    xor ax,ax
    mov ds,ax               ; anchor is at physical 0000:0500
    mov al,[RAM_PROBE_OFF]   ; save original anchor byte in AL
    mov byte [RAM_PROBE_OFF],0x5a
    mov bx,0x1000           ; first candidate: physical 10500h (64 KiB)
    mov cx,120              ; 64,72,...,1016 KiB boundaries
.probe:
    mov es,bx
    mov dl,[es:RAM_PROBE_OFF] ; save byte before the destructive checks
    mov byte [es:RAM_PROBE_OFF],0x55
    cmp byte [es:RAM_PROBE_OFF],0x55
    jne .absent
    cmp byte [RAM_PROBE_OFF],0x5a
    jne .absent             ; candidate aliases the resident anchor
    mov byte [es:RAM_PROBE_OFF],0xaa
    cmp byte [es:RAM_PROBE_OFF],0xaa
    jne .absent
    cmp byte [RAM_PROBE_OFF],0x5a
    jne .absent
    ; Both patterns read back and neither changed the anchor.
    mov [es:RAM_PROBE_OFF],dl
    add bx,0x0200           ; next 8 KiB block (512 paragraphs)
    loop .probe
    jmp short .full
.absent:
    ; Unwritable/open-bus memory OR the first mirror ends usable RAM.
    ; Restore even when this address aliases the anchor.
    mov [es:RAM_PROBE_OFF],dl
    jmp short .found
.full:
    ; No alias through 1016 KiB: full 1 MiB, except the top 4 KiB ROM.
    mov word [cs:mrt_tpa_len],0xf700
    mov word [cs:ram_kib],1024
    jmp short .done
.found:
    ; BX holds the boundary in paragraphs, before workspace reservation.
    sub bx,0x0800
    mov [cs:mrt_tpa_len],bx
    add bx,0x0800
    mov cl,6
    shr bx,cl
    mov [cs:ram_kib],bx
.done:
    mov [RAM_PROBE_OFF],al
    pop es
    pop ds
    pop dx
    pop cx
    pop bx
    pop ax
    ret

GETIOBF:
    mov al,[iobyte]
    ret

SETIOBF:
    mov [iobyte],cl
    ret

init_msg db 13,10,'CP/M-86 v1.1 for FM-11 series',13,10,0
ram_msg db 13,10,'        RAM ',0
tpa_msg db 'KiB / TPA ',0
kib_crlf_msg db 'KiB',13,10,13,10,0
ram_kib dw 0
wboot_sync_error_msg db 13,10,'Cache flush error',13,10,0
cur_disk db 0
iobyte db 0                ; initialized in INIT; full byte kept for STAT
uc1_next db 0              ; 0=local, 1=serial; tie-break preference
cur_track dw 0
cur_sector dw 0
dma_off dw 0x80
dma_seg dw 0
; ----------------------------------------------------------------------
; Common 2D/2HD 256-byte physical-sector transport, direct 8088 path.
;
; Entry for both functions:
;   AL = CP/M drive 0..7; CH = cylinder; DH = head;
;   CL = physical sector number. 2D uses CH0/FD18, 2HD CH1/FD30.
;   Fixed DMA buffer = CS:fdc2d_buffer; AH is mode scratch, all other
;   general registers are preserved.
; Return CF=0 for one complete physical sector transfer, CF=1 on error.
;
; These are physical 256-byte (2D) or 1024-byte (2HD) transfers used by the CP/M-86
; READ/WRITE entries above. Only the selected DMA channel is programmed.
; ----------------------------------------------------------------------
fdc2d_read:
    mov ah,0x44              ; CH0, single, I/O -> memory
    jmp short fdc_single

fdc2d_write:
    mov ah,0x48              ; CH0, single, memory -> I/O
fdc_single:
    mov byte [fdc_direct],0
    jmp short fdc2d_transfer
; AL=drive, CH=cylinder, CL=sector (1-based), DH=head.
; Cache caller supplies physical DMA bank/offset for one sector.
fdc_write_direct:
    mov ah,0x48
fdc2d_transfer:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push bp
    mov bp,dx                ; preserve head in DH before DX becomes I/O port

    mov bx,ax                ; BL=logical drive, BH=8237 CH0 mode
    cmp bl,8
    jae .invalid
    cmp dh,1
    ja .invalid
    cmp cl,1
    jb .invalid
    cmp bl,4
    jb .validate_2d
    inc bh                   ; CH0 mode 44/48 -> CH1 45/49
    cmp ch,77
    jae .invalid
    cmp cl,8
    ja .invalid
    jmp .validated
.validate_2d:
    cmp ch,40
    jae .invalid
    cmp cl,16
    ja .invalid
    jmp .validated
.invalid:
    jmp .bad               ; 8086 conditional branches have 8-bit reach
.validated:
    call disk_retry
    jmp .restore

.attempt:
    ; Type I commands must never run with the selected DMA channel enabled.
    call dma_mask
    call fdc_seek
    jnc .positioned
    ret
.positioned:
    cmp byte [fdc_direct],0
    jne .cache_dma
    ; Convert the real-mode CS:offset into an 8237 bank:offset address.
    ; Even the largest sector must not cross a 64 KiB DMA page boundary.
    mov ax,cs
    mov di,fdc2d_buffer
    call dma_linear
    cmp ax,0xfc00
    jbe .dma_ok
    stc
    ret
.dma_ok:
    mov si,ax                ; 16-bit DMA address
    mov di,dx                ; DMA bank (bits 16..19)
    jmp short .dma_count_ready
.cache_dma:
    mov si,[fdc_direct_addr]
    xor ax,ax
    mov al,[fdc_direct_bank]
    mov di,ax
.dma_count_ready:
    mov ax,255
    test bh,1
    jz .program
    mov ax,1023
.program:
    call dma_program

    mov dx,0xfd1a           ; sector register; track set by fdc_seek
    test bh,1
    je .sector_port
    mov dl,0x32
.sector_port:
    mov al,cl
    out dx,al
    mov ax,bp                ; original caller DH, not port high byte FDh
    mov al,ah
    mov dx,0xfd1c           ; FD1C or FD34: side
    test bh,1                ; 8237 mode bit 0 = standard FDC channel
    jz .side_ready
    mov dl,0x34
    or al,0x40
.side_ready:
    out dx,al                ; drive already selected by fdc_seek

    call dma_unmask
    mov dx,0xfd18
    test bh,1
    je .command_port
    mov dl,0x30
.command_port:
    mov ax,0x9c80           ; READ SECTOR + Type II read error mask
    test bh,0x08            ; 8237 memory -> I/O for WRITE
    jz .start
    mov ax,0xfca0           ; WRITE SECTOR + Type II write error mask
.start:
    out dx,al
    mov cx,16               ; allow command/status synchronization
.command_delay:
    loop .command_delay

    ; Poll with the command-specific error mask; AH survives IN AL.
    call disk_timer_start
.poll:
    in al,dx
    test al,ah
    jnz .poll_failed
    test al,0x03            ; BUSY or DRQ
    jz .poll_done
    call disk_timer_pending
    jz .poll
.poll_failed:
    and al,ah
    test al,0x40            ; write protected (only on write commands)
    jz .fail
    mov byte [disk_attempts],1 ; stop after this failure
.fail:
    stc                     ; caller masks DMA and aborts
    ret
.poll_done:
    call dma_terminal
    jz .fail                ; selected DMA channel did not reach TC
    clc
    ret
.bad:
    stc
.restore:
    pop bp
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; BL = logical drive 0..7; BH encodes DMA mode/channel.
; SI = independent position-table index for the selected physical drive.
fdc_position_index:
    mov si,bx
    and si,7
    ret

; AL = logical drive 0..7. Select unit, enable mini-FDC motor.
; Returns DX = command/status port (FD18 or FD30).
fdc_select:
    mov dx,0xfd1d
    test al,4
    jnz .standard
    or al,0x80
    jmp short .select
.standard:
    and al,3
    mov dl,0x35
.select:
    out dx,al
    sub dx,5
    ret

; CH = desired cylinder, BL = logical drive, BH = DMA mode.
; Preserve BX/CX/BP; only AX/DX/SI are scratch. DMA is masked by caller.
; Each controller has one TRACK register shared by its four drives;
; restore the selected drive's saved position BEFORE issuing SEEK.
fdc_seek:
    call fdc_position_index
    mov al,bl
    call fdc_select
    call fdc_wait_idle
    jc .done
    mov al,[fdc_cylinder+si]
    cmp al,0xff
    jne .known
    mov al,0x0b              ; RESTORE, no verify
    call fdc_type1
    jc .done
    xor al,al
    mov [fdc_cylinder+si],al
.known:
    inc dx                   ; restore controller TRACK register
    out dx,al
    dec dx
    cmp al,ch
    je .success
    add dx,3                 ; DATA = requested SEEK destination
    mov al,ch
    out dx,al
    sub dx,3
    mov al,0x1b              ; SEEK, no verify
    call fdc_type1
    jc .done
    mov [fdc_cylinder+si],ch
.success:
    clc
.done:
    ret

; Wait for Type I completion. Bit 1 is INDEX, not DRQ in Type I status.
; Allow BUSY to assert before polling; keep the requested CH/CL intact.
fdc_type1:
    out dx,al
    push cx
    mov cx,16
.delay:
    loop .delay
    pop cx
    call fdc_wait_idle
    jc .done
    test al,0x90             ; not ready or seek error
    jz .done                 ; TEST clears CF
    stc
.done:
    ret

; Obtain Type-I status without moving the head. D0 when idle does
; not raise INTRQ. Never change a cache window before this check.
; CF=1 on error; report WP here, through the active IOBYTE console.
; Clobbers AX/BX/CX/DX/SI. A controller still BUSY after the full
; idle wait gets one FORCE INTERRUPT recovery, as on the physical
; transfer path; without it every WRITE would repeat the long
; timeout and fail, while a READ could still recover the FDC.
fdc_check_write:
    mov al,[cur_disk]
    cmp al,8
    jae .ok                 ; HDD is not an MB8877A
    call fdc_select
    call fdc_wait_idle
    jnc .idle
    mov bl,[cur_disk]
    mov bh,bl
    mov cl,2
    shr bh,cl               ; BH bit 0 = standard FDC (E:..H:)
    call fdc_recover        ; mask DMA, forget cylinder, D0; DX=port
    call fdc_wait_idle
    jc .done
.idle:
    mov al,0xd0
    out dx,al
    mov cx,32               ; allow command/status synchronization
.delay:
    loop .delay
    in al,dx
    test al,0x40
    jz .done
    mov si,write_protect_msg
    call console_puts
    stc
    ret
.ok:
    clc
.done:
    ret

write_protect_msg db 13,10,"Write protected",13,10,0

fdc_wait_idle:
    ; 15-second hardware deadline also covers full-stroke SEEK.
    call disk_timer_start
.poll:
    in al,dx
    test al,1
    jz .done
    call disk_timer_pending
    jz .poll
    stc
.done:
    ret

; Cold init and cache reset/media login must forget hardware positions.
; Keep registers and FLAGS unchanged (also used after direct-I/O utility).
fdc_forget_all:
    push ax
    mov ax,0xffff
    mov [fdc_cylinder],ax
    mov [fdc_cylinder+2],ax
    mov [fdc_cylinder+4],ax
    mov [fdc_cylinder+6],ax
    pop ax
    ret

; Controller-specific recovery. BH=mode, BL=logical drive 0..7.
; Return DX=FDC status port. Keep original request in CX/BP/BX.
fdc_recover:
    call dma_mask
    call fdc_position_index
    mov byte [fdc_cylinder+si],0xff
    mov dx,0xfd18
    test bh,1
    jz .abort
    mov dl,0x30
.abort:
    mov al,0xd0
    out dx,al
    in al,dx
    ret

; All 8237 disk channels use the same mode encoding (BH, bits 1:0).
; AX=segment, DI=offset -> DX:AX=physical address. No DMA I/O.
dma_linear:
    mov dx,16
    mul dx
    add ax,di
    adc dx,0
    ret

; AX=byte count minus one, SI=address, DI=bank; caller masked channel.
; Preserve BX/CX/SI/DI/BP, clobber AX/DX. Clear stale TC exactly once.
dma_program:
    push ax
    xor al,al
    out 0x1c,al
    xor dx,dx
    mov dl,bh
    and dl,3
    shl dl,1
    add dl,0x10
    mov ax,si
    out dx,al
    mov al,ah
    out dx,al
    inc dx
    pop ax
    out dx,al
    mov al,ah
    out dx,al
    mov dl,bh
    and dl,3
    add dl,0x20
    mov ax,di
    out dx,al
    mov al,bh
    out 0x1b,al
    in al,0x18
    ret

dma_mask:
    mov al,bh
    and al,3
    or al,4
    out 0x1a,al
    ret

dma_unmask:
    mov al,bh
    and al,3
    out 0x1a,al
    ret

; Mask channel, consume TC once, ZF=0 iff selected channel completed.
; Clobbers AL and CL; retry wrapper restores the original request.
dma_terminal:
    call dma_mask
    in al,0x18
    mov cl,bh
    and cl,3
    shr al,cl
    test al,1
    ret

; Common retry counter. Both callbacks preserve BX/BP. The FDC may
; consume CX and rebuild SI/DI; HDD keeps its computed DMA address.
; FDC write protect ends the current retry loop. Never send FDC recovery
; commands to the MDC; instead wait for it to become command-ready,
; draining a result phase that arrived after hdd_wait timed out.
disk_retry:
    mov byte [disk_attempts],3
.retry:
    push cx
    test bh,2
    jnz .hdd
    call fdc2d_transfer.attempt
    jmp short .result
.hdd:
    call hdd_transfer_buffer.attempt
.result:
    pop cx
    jnc .done
    test bh,2
    jnz .next
    call fdc_recover
.next:
    dec byte [disk_attempts]
    jz .bad
    test bh,2
    jnz .hdd_ready
    call fdc_wait_idle
    jnc .retry
    jmp short .bad
.hdd_ready:
    call hdd_ready
    jnc .retry
.bad:
    stc
.done:
    ret

; PTM timer 3: 19200 Hz / 8, 15 s, continuous, no IRQ.
; Explicitly acknowledge stale timeout. Preserve registers; pending returns ZF=1.
disk_timer_start:
    push ax
    mov ax,0x9f8c
    jmp short timer_load
sub_timer_start:
    push ax
    mov ax,0xaf04           ; 1199 = 0.5 s at 2400 Hz
timer_load:
    push dx
    pushf
    cli
    mov dx,0xfd3e
    out dx,al
    inc dx
    mov al,ah
    out dx,al
    mov dl,0x39             ; acknowledge any stale T3 timeout
    in al,dx
    mov dl,0x3e             ; status then counter MSB clears flag
    in al,dx
    popf
    pop dx
    pop ax
    ret
disk_timer_pending:
    push ax
    push dx
    mov dx,0xfd39
    in al,dx
    test al,4
    pop dx
    pop ax
    ret

%include "src/cbios_hdd.inc"
%include "src/cbios_track_cache.inc"

; DMA bounce buffer, never exposed as a logical CP/M record.
fdc_direct db 0
fdc_direct_addr dw 0
fdc_direct_bank db 0
disk_attempts db 0
fdc_cylinder: times 8 db 0xff ; A:..H: unknown until RESTORE
; The bounce buffer is scratch RAM, not initialized resident data.
fdc2d_buffer equ DISK_WORK_BASE+0x480

; Eight physical drives: A:..D: 2D/CH0, E:..H: 2HD/CH1.
; Every DPH has private CSV/ALV, using a shared 128-byte directory buffer.
; See docs/architecture.md for the provisional 2D filesystem layout.
dph_table:
    dw dph0,dph1,dph2,dph3,dph4,dph5,dph6,dph7,dph8

dph0:
    dw 0,0,0,0
    dw dirbuf,dpb_2d,csv0,alv0
dph1:
    dw 0,0,0,0
    dw dirbuf,dpb_2d,csv1,alv1
dph2:
    dw 0,0,0,0
    dw dirbuf,dpb_2d,csv2,alv2
dph3:
    dw 0,0,0,0
    dw dirbuf,dpb_2d,csv3,alv3
dph4:
    dw 0,0,0,0
    dw dirbuf,dpb_2hd,csv4,alv4
dph5:
    dw 0,0,0,0
    dw dirbuf,dpb_2hd,csv5,alv5
dph6:
    dw 0,0,0,0
    dw dirbuf,dpb_2hd,csv6,alv6
dph7:
    dw 0,0,0,0
    dw dirbuf,dpb_2hd,csv7,alv7
dph8:
    dw 0,0,0,0
    dw dirbuf,dpb_hdd,0,alv8

; 40 cylinders * 2 sides * 16 sectors * 256 bytes = 320 KiB.
; One CP/M logical track is one side: 32 * 128-byte records.
; Reserve four side-tracks for the 0x3E00-byte CP/M-86 resident
; image (62 physical sectors): 76 * 4 KiB / 2 KiB = 152 blocks.
dpb_2d:
    dw 32                 ; SPT: 128-byte records per side-track
    db 4,15,1             ; BSH, BLM, EXM (DSM < 256, 2 KiB blocks)
    dw 151                ; DSM: blocks 0..151
    dw 127                ; DRM: 128 directory entries
    db 0xc0,0             ; AL0/AL1: two directory blocks reserved
    dw 32                 ; CKS: (DRM+1)/4
    dw 4                  ; OFF: four reserved side-tracks (2 cylinders)

; 2HD: 77 cylinders x 2 heads x 8 x 1024-byte MFM sectors.
; Four side-tracks (two cylinders) reserved for IPL and resident image.
; 150 remaining side-tracks = 1228800 bytes -> 300 full 4 KiB blocks.
; DSM=299 uses 16-bit allocation entries (8 pointers per directory entry).
dpb_2hd:
    dw 64                 ; SPT: 8 physical sectors x 8 records
    db 5,31,1             ; BSH=5 4 KiB, BLM=31, EXM=1 (DSM >= 256)
    dw 299                ; DSM: block numbers 0..299
    dw 127                ; DRM: 128 directory entries
    db 0x80,0             ; AL0/AL1: block 0 reserved for directory
    dw 32                 ; CKS
    dw 4                  ; OFF: four reserved side-tracks

; I: whole HDD, 32x256 physical sectors per head-track.
; 64 logical 128-byte records; reserve first cylinder (OFF=heads).
; 16-KiB allocation blocks, 512 directory entries; sensed DSM.
dpb_hdd:
    dw 64
    db 7,127,7
    dw 0                     ; DSM filled from sense
    dw 511                   ; 512 directory entries
    db 0x80,0
    dw 0                     ; no checksum vector on fixed disk
    dw 0                     ; OFF filled from heads

; Disk workspace addresses are near offsets in the resident segment.
; The DPHs point to these RAM-only buffers, not to bytes in the image.
; Keep each CSV/ALV private to its drive; HDD uses no CSV.
dirbuf equ DISK_WORK_BASE
csv0 equ dirbuf+128
csv1 equ csv0+32
csv2 equ csv1+32
csv3 equ csv2+32
csv4 equ csv3+32
csv5 equ csv4+32
csv6 equ csv5+32
csv7 equ csv6+32
alv0 equ csv7+32
alv1 equ alv0+20
alv2 equ alv1+20
alv3 equ alv2+20
alv4 equ alv3+20
alv5 equ alv4+38
alv6 equ alv5+38
alv7 equ alv6+38
alv8 equ alv7+38
disk_work_end equ alv8+514     ; maximum ~4103 allocation blocks
%if disk_work_end > fdc2d_buffer || fdc2d_buffer+1024 > DISK_WORK_BASE+DISK_WORK_SIZE
%error "disk tables or DMA buffer overlap the reserved workspace"
%endif

; CP/M-86 Memory Region Table (GETSEGT). INIT detects RAM, then
; reserves disk workspace below and both cache windows above the TPA.
mrt:
    db 1
mrt_tpa_start:
    dw 0x0800
mrt_tpa_len:
    dw 0x7800

; Cold start only; DS=ES=CS, interrupts disabled. INIT has just
; measured the available paragraphs from 0800h. Clear the entire
; reservation (including padding), then remove it from the MRT.
; Do not do this on WBOOT: BDOS owns the live CSV/ALV contents.
init_disk_work:
    cld
    xor ax,ax
    mov di,DISK_WORK_BASE
    mov cx,DISK_WORK_SIZE/2
    rep stosw
    mov word [mrt_tpa_start],TPA_START_SEG
    sub word [mrt_tpa_len],DISK_WORK_PARAS
    ret

; Cold-start banner, using the selected console in both builds.
print_startup:
    mov si,init_msg
    call console_puts
    mov si,ram_msg
    call console_puts
    mov ax,[ram_kib]
    call console_put_u16_dec
    mov si,tpa_msg
    call console_puts
    mov ax,[mrt_tpa_len]    ; after reserving both cache windows
    mov cl,6
    shr ax,cl
    call console_put_u16_dec
    mov si,kib_crlf_msg
    jmp console_puts

; DS:SI = NUL-terminated text. CONOUT preserves CX/SI.
console_puts:
    cld
.next:
    lodsb
    test al,al
    jz .done
    mov cl,al
    call CONOUT
    jmp short .next
.done:
    ret

; AX = unsigned decimal value. Use DI as digit count because
; CONOUT takes its character argument in CL.
console_put_u16_dec:
    xor di,di
    mov bx,10
.convert:
    xor dx,dx
    div bx
    push dx
    inc di
    test ax,ax
    jnz .convert
.emit:
    pop cx
    add cl,'0'
    call CONOUT
    dec di
    jnz .emit
    ret

%include "src/cbios_local_console.inc"
%include "src/cbios_ansi.inc"

; Private, fixed-offset FAR-call ABI compatible with PC-9801 CP/M-86.
; BIOS resides at 0400:2500, so API offsets are resident-system offsets.
CACHE_SYNC_OFS  equ 0x3DD8
CACHE_RESET_OFS equ 0x3DDC

; Entry from transient CMDs or WBOOT: caller's DS can point to DSEG.
; Keep all general registers and DS; CF=1 if any write-back failed.
CACHE_SYNC:
    push ds
    push cs
    pop ds
    call cache_flush_all
    pop ds
    ret

; Never invalidate dirty data after a failed write-back.
CACHE_RESET:
    push ds
    push cs
    pop ds
    call cache_flush_all
    jc .failed
    call cache_invalidate
    clc
.failed:
    pop ds
    ret

; Keep the same 4-byte CALL near/RETF stubs as the PC-9801 BIOS.
; The fixed offsets are relative to the complete 0400:0000 resident,
; whose 0x2500-byte CCP/BDOS core precedes this 0x1900-byte CBIOS.
bios_used_end:
times (CACHE_SYNC_OFS - 0x2500) - ($ - bios_start) db 0
    call CACHE_SYNC
    retf
    call CACHE_RESET
    retf

; Use the 32-byte tail after the fixed FAR stubs. This keeps their
; addresses and the legacy FORMAT /S INIT signature unchanged.
resolve_boot_drive:
    cmp cl,8
    jae .cold_drive_ready       ; HDD remains I:
    mov dx,0xFD23
    in al,dx
    not al
    and al,3
    or cl,al
    mov [cur_disk],cl
    mov [0x24b7],cl
.cold_drive_ready:
    ret

; Pad the CBIOS itself (not the optional 0x2500-byte preceding core).
times BIOS_SIZE - ($ - bios_start) db 0
