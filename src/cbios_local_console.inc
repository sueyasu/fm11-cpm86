; FM-11 8088 native display/keyboard console.
; Hardware protocol from NitrOS-9 fm11console.asm and CP/M-80 ioserver.asm.
; CONSOLE_LOCAL is an 8086 build-time choice; the serial paths remain in
; cbios.asm for the diagnostic image and for explicit serial builds.
;
; FD05: bit 7 HALT display CPU request, bit 0 CPU-card selection (keep 0).
; FC80/FC81 = leading zeroes, FC82 = sub command, FC83 = parameter/result
; FC84 = INKEY 2 returned keycode low byte.
; Command 12h = CHARACTER OUT, 2Dh = INKEY 2.
SUB_CPU_CTRL equ 0xFD05
SUB_MAILBOX  equ 0xFC80
SUB_CHAROUT  equ 0x12
SUB_STRINGOUT equ 0x03
SUB_INKEY2   equ 0x2D

; AL=command, AH=parameter. On success CF=0, AH=status/result FC83,
; AL=data/result FC84. On failure CF=1.
; Never touches DS/ES/SS, SI/DI/BP or the caller's other registers.
local_subcall:
    push bx
    push cx
    push dx
    mov bx,ax
    mov dx,SUB_CPU_CTRL
    mov cx,0xffff
.wait_ready:
    in al,dx
    test al,0x80
    jz .halt
    loop .wait_ready
    jmp .failed
.halt:
    mov al,0x80
    out dx,al
    mov cx,0xffff
.wait_halt:
    in al,dx
    test al,0x80
    jnz .install
    loop .wait_halt
    xor al,al
    out dx,al
    jmp .failed
.install:
    mov dx,SUB_MAILBOX
    xor al,al
    out dx,al
    inc dx
    out dx,al
    inc dx
    mov al,bl
    out dx,al
    inc dx
    mov al,bh
    out dx,al
    inc dx
    cmp bl,0x20
    je .rect
    cmp bl,SUB_STRINGOUT
    jne .single
    push si
    xor cx,cx
    mov cl,bh
    jcxz .filled
    or si,si
    jz .spaces
.copy:
    mov al,[si]
    inc si
    out dx,al
    inc dx
    loop .copy
    jmp short .filled
.spaces:
    mov al,' '
.fill:
    out dx,al
    inc dx
    loop .fill
.filled:
    pop si
    jmp short .release
.rect:
    dec dx
    push si
    mov cx,11
    jmp .copy
.single:
    xor al,al
    out dx,al
.release:
    xor al,al
    mov dx,SUB_CPU_CTRL
    out dx,al
    mov cx,0xffff
.wait_complete:
    in al,dx
    test al,0x80
    jz .completed
    loop .wait_complete
    jmp .failed
.completed:
    mov dx,SUB_MAILBOX+3
    in al,dx
    mov ah,al
    inc dx
    in al,dx
    clc
    jmp short .return
.failed:
    stc
.return:
    pop dx
    pop cx
    pop bx
    ret

; Byte to native FM-11 CHARACTER OUT, not ANSI/VT100 passthrough.
; Input AL=byte; preserves all general registers; CF reports transport failure.
local_putc:
    jmp ansi_putc

; Uninterpreted native character/command byte for the ANSI translator.
local_native_putc:
    push ax
    mov ah,al
    mov al,SUB_CHAROUT
    call local_subcall
    pop ax
    ret

; CL=count (1..124), DS:SI=bytes, SI=0 repeats spaces.
; Preserve all registers and return transport CF.
local_native_block:
    push ax
    mov ah,cl
    mov al,SUB_STRINGOUT
    call local_subcall
    pop ax
    ret

local_native_rect:
    push ax
    mov ax,0x0b20
    call local_subcall
    pop ax
    ret

local_puts:
.next:
    lodsb
    or al,al
    jz .end
    call local_putc
    jmp short .next
.end:
    ret

; Store locally fetched bytes to make CONST non-destructive.
; Arrow keys are delivered as ESC [ A/B/C/D.
; 0114h is the FM-11 DEL key; INKEY2 other extended codes ignored.
local_poll:
    cmp byte [local_key_valid],0
    jne .done
    cmp byte [local_seq_count],0
    je .fetch
    mov al,[local_seq_first]
    mov [local_key_byte],al
    mov al,[local_seq_second]
    mov [local_seq_first],al
    mov byte [local_seq_second],0
    dec byte [local_seq_count]
    mov byte [local_key_valid],1
    clc
    ret
.fetch:
%if CONSOLE_IRQ
    cmp byte [local_irq_enabled],0
    je .poll_raw
    push bx
    xor bx,bx
    mov bl,[local_irq_tail]
    cmp bl,[local_irq_head]
    je .irq_empty
    mov al,[local_irq_fifo+bx]
    inc bl
    and bl,31
    mov [local_irq_tail],bl
    pop bx
    ; Native cooked cursor codes (flag 8 clear).
    ; Literal control characters sharing these codes are indistinguishable.
    cmp al,0x1e
    je .up
    cmp al,0x1f
    je .down
    cmp al,0x1d
    je .left
    cmp al,0x1c
    je .right
    jmp .store
.irq_empty:
    pop bx
    jmp .done
.poll_raw:
%endif
    xor ah,ah
    mov al,SUB_INKEY2
    call local_subcall
    jc .error
    cmp ah,0
    jne .extended
    or al,al               ; 0 means no key from INKEY2
    jz .done
    jmp short .store
.extended:
    cmp ah,1
    jne .done
    cmp al,0x14
    je .delete
    cmp al,0x16
    je .up
    cmp al,0x17
    je .down
    cmp al,0x18
    je .left
    cmp al,0x19
    je .right
    jmp .done
.delete:
    mov al,0x7f
    jmp short .store
.up:
    mov ah,'A'
    jmp short .arrow
.down:
    mov ah,'B'
    jmp short .arrow
.left:
    mov ah,'D'
    jmp short .arrow
.right:
    mov ah,'C'
.arrow:
    mov byte [local_seq_first],'['
    mov [local_seq_second],ah
    mov byte [local_seq_count],2
    mov al,0x1b
.store:
    mov [local_key_byte],al
    mov byte [local_key_valid],1
.done:
    clc
    ret
.error:
    stc
    ret

local_const:
    call local_poll
    jc .error
    xor al,al
    cmp byte [local_key_valid],0
    je .done
    dec al                 ; CP/M CONST expects 0xFF for ready
.done:
    clc
    ret
.error:
    mov al,0               ; no key, preserve transport CF
    ret

local_conin:
.wait:
    call local_poll
    jc .wait
    cmp byte [local_key_valid],0
%if CONSOLE_IRQ
    jne .ready
    cmp byte [local_irq_enabled],0
    je .wait
    ; Atomic empty check; preserve caller IF.
    pushf
    cli
    mov al,[local_irq_head]
    cmp al,[local_irq_tail]
    jne .retry
    ; Allow pending IRQs even if caller entered with IF clear.
    ; Do not depend on HLT wakeup in the original emulator.
    ; NOP passes the STI shadow; self-exchanges are an optional
    ; fm11-emulator idle hint, ordinary instructions on real hardware.
    sti
    nop
    db 0x87,0xdb,0x87,0xd2 ; XCHG BX,BX / XCHG DX,DX
.retry:
    popf
    jmp .wait
.ready:
%else
    je .wait
%endif
    mov al,[local_key_byte]
    mov byte [local_key_valid],0
    clc
    ret

local_key_valid   db 0
local_key_byte    db 0
local_seq_count   db 0
local_seq_first   db 0
local_seq_second  db 0

%if CONSOLE_IRQ
; The boot ROM initializes PIC base 08h, single 8259 at ports 00/01.
; Reserve 35 bytes of the BIOS work area, not the on-disk CBIOS.
local_irq_fifo equ BIOS_WORK+256
local_irq_head equ local_irq_fifo+32
local_irq_tail equ local_irq_fifo+33
local_irq_enabled equ local_irq_fifo+34

local_irq_init:
    push ax
    push bx
    push dx
    push ds
    xor ax,ax
    mov ds,ax
    mov word [0x0b*4],local_irq_handler
    mov [0x0b*4+2],cs
    pop ds
    mov byte [local_irq_head],0
    mov byte [local_irq_tail],0
    mov byte [local_irq_enabled],0
    ; Acknowledge stale ATTENTION before enabling notification.
    mov dx,0xfd04
    in al,dx
    test al,1
    jz .enable
    out dx,al
.enable:
    ; Select native cooked key mapping (clear flag 8), then set flag 12.
    mov ax,0x080e
    call local_subcall
    jc .done
    mov ax,0x0c0f
    call local_subcall
    jc .done
    ; FC80 is the mailbox result, not FC83/84.
    mov dx,SUB_MAILBOX
    in al,dx
    or al,al
    jnz .done
    mov byte [local_irq_enabled],1
    in al,1
    and al,0xf7
    out 1,al
.done:
    pop dx
    pop bx
    pop ax
    ret

; IRQ3, asynchronous SUB EVENT. Read FD04 once, then FD20/22/21.
; No mailbox commands or blocking waits in ISR. Drop newest if full.
local_irq_handler:
    push ax
    push bx
    push dx
    push ds
    push cs
    pop ds
    mov dx,0xfd04
    in al,dx
    test al,1
    jz .eoi
    mov dx,0xfd20
    in al,dx
    mov ah,al
    add dx,2
    in al,dx
    mov bl,al
    dec dx
    in al,dx
    test ah,8
    jz .ack
    test al,1
    jnz .ack
    mov ah,bl
    xor bx,bx
    mov bl,[local_irq_head]
    mov al,bl
    inc al
    and al,31
    cmp al,[local_irq_tail]
    je .ack
    mov [local_irq_fifo+bx],ah
    mov [local_irq_head],al
.ack:
    mov dx,0xfd04
    xor al,al
    out dx,al
.eoi:
    mov al,0x63
    out 0,al
    pop ds
    pop dx
    pop bx
    pop ax
    iret
%endif
