; FM-11 8088 2HD disk IPL, boot ROM entry 07C0:0000.
; Fits four 128-byte FM boot sectors on C0/H0. The first action is relocation
; from physical 07C00h to 01000h, because the 0x3E00-byte resident
; image loaded at 04000h..07DFFh would overwrite the running IPL.
; Normal boot is silent until CBIOS startup; errors halt.
cpu 8086
bits 16
org 0


SER_STATUS equ 0xFD07
DMA_ADDR   equ 0x12
DMA_COUNT  equ 0x13
DMA_TC     equ 0x18
DMA_MASK   equ 0x1A
DMA_MODE   equ 0x1B
DMA_FF     equ 0x1C
DMA_BANK   equ 0x21
FDC_CMD    equ 0xFD30
FDC_TRACK  equ 0xFD31
FDC_SIDE   equ 0xFD34

start:
    jmp short relocate
    times 13 db 0

relocate:
    cli
    xor ax,ax
    mov ss,ax
    mov sp,0x9000             ; private IPL stack
    ; Release PTM reset, select CR3, external clock /8, no IRQ.
    mov dx,0xfd39
    mov al,1
    out dx,al
    dec dx
    mov al,0x80
    out dx,al
    inc dx
    xor al,al
    out dx,al
    dec dx
    inc ax
    out dx,al
    push cs
    pop ds
    mov dx,SER_STATUS
    ; The original FM-11 boot ROM can leave USART0 initialized with
    ; DTR asserted and a named-pipe terminal connected. Resetting its
    ; 8251 then drives DTR low and CNamedPipe::DoClose() disconnects it.
    ; Reuse an already-enabled transmitter without touching command port.
    in al,dx
    test al,1                  ; TxRDY
    jnz .serial_ready
    ; On a cold, disabled USART use the proven 8251 reset sequence.
    ; No active transmitter is available in that case.
    xor al,al
    out dx,al
    out dx,al
    out dx,al
    mov al,0x40
    out dx,al
    mov al,0x4E
    out dx,al
    mov al,0x37               ; DTR and TxEN asserted
    out dx,al
.serial_ready:
    mov ax,0x0100
    mov es,ax
    xor si,si
    xor di,di
    mov cx,256
    cld
    rep movsw
    jmp 0x0100:boot

boot:
    xor ax,ax
    mov ds,ax
    ; FD23 bits 0..1 are active-low physical boot drive switches.
    mov dx,0xFD23
    in al,dx
    not al
    and al,3
    mov [cs:boot_unit],al
    mov bx,0x4000             ; 8237 CH1 physical DMA destination
    xor bp,bp                 ; cylinder
    mov di,1                  ; C0/H1: first 256-byte resident sector
    mov si,1                  ; C0/H0 contains 128-byte FM IPL sectors
.loop:
    mov ax,256
    mov [cs:transfer_bytes],ax
    call read_run
    jc halt
    add bx,[cs:transfer_bytes]
    cmp bx,0x7E00
    je loaded
    inc si
    cmp si,27
    jb .loop
    mov si,1
    inc di
    cmp di,2
    jb .loop
    xor di,di
    inc bp
    jmp .loop

loaded:
    mov ax,0x0400
    mov es,ax
    cmp byte [es:0x2500],0xE9
    jne halt
    jmp 0x0400:0x2500

halt:
    cli
.again:
    hlt
    jmp .again

; BX=DMA destination (bank 0); BP=cylinder; DI=head; SI=sector.
; Preserves BX/BP/DI/SI, clobbers AX/CX/DX.
; Return CF=0 only when FDC succeeded and DMA terminal count asserted.
read_run:
    mov dx,DMA_MASK
    mov al,5                 ; mask channel 1
    out dx,al
    call position_head
    jnc .positioned
    ret                       ; DMA remains masked on positioning error
.positioned:
    mov dx,DMA_FF
    xor al,al
    out dx,al
    mov dx,DMA_ADDR
    mov ax,bx
    out dx,al
    mov al,ah
    out dx,al
    mov dx,DMA_COUNT
    mov ax,[cs:transfer_bytes]
    dec ax
    out dx,al
    mov al,ah
    out dx,al
    xor al,al
    mov dx,DMA_BANK
    out dx,al
    mov dx,DMA_MODE
    mov al,0x45              ; channel 1, I/O to RAM
    out dx,al
    mov dx,DMA_TC
    in al,dx
    mov dx,FDC_TRACK+1        ; sector register
    mov ax,si
    out dx,al                 ; sector
    mov dx,FDC_SIDE
    mov ax,di
    or al,0x40               ; system sectors are MFM (C0/H1 onward)
    out dx,al                 ; head
    mov dx,DMA_MASK
    mov al,1
    out dx,al                 ; unmask DMA CH1
    mov dx,FDC_CMD
    mov al,0x80
    out dx,al                 ; FDC READ
    call disk_timer_start
.poll:
    in al,dx
    test al,0x10
    jnz .poll_bad
    test al,3                 ; BUSY or DRQ
    jz .poll_complete
    call disk_timer_pending
    jz .poll
.poll_bad:
    mov al,0xd0
    out dx,al
    jmp .bad
.poll_complete:
.complete:
    or al,al
    jnz .bad
    mov dx,DMA_TC
    in al,dx
    test al,2                ; DMA channel 1 terminal count
    jz .bad
    clc
    jmp .finish
.bad:
    stc
.finish:
    pushf
    mov dx,DMA_MASK
    mov al,5                 ; mask channel 1 on exit
    out dx,al
    popf
    ret

; The boot ROM loads four 128-byte FM sectors as a 512-byte first-stage image.
position_head:
    ; Keep the ROM-selected physical unit for every read/seek.
    mov dx,FDC_SIDE+1
    mov al,[cs:boot_unit]
    out dx,al
    mov dx,FDC_CMD
    call wait_type1_idle
    jc .done
    cmp byte [cs:physical_cyl],0xff
    jne .known
    mov al,0x0b               ; RESTORE without verify
    call type1
    jc .done
    mov byte [cs:physical_cyl],0
.known:
    mov ax,bp
    cmp al,[cs:physical_cyl]
    je .ok
    mov dx,FDC_TRACK+2        ; DATA = destination cylinder
    out dx,al
    mov dx,FDC_CMD
    mov al,0x1b               ; SEEK without verify
    call type1
    jc .done
    mov ax,bp
    mov [cs:physical_cyl],al
.ok:
    clc
.done:
    ret

type1:
    out dx,al
    mov cx,16
.delay:
    loop .delay
    call wait_type1_idle
    jc .done
    test al,0x90              ; not ready / seek error
    jz .done
    stc
.done:
    ret

wait_type1_idle:
    call disk_timer_start
.poll:
    in al,dx
    test al,1                 ; Type I bit 1 is INDEX, not DRQ
    jz .done
    call disk_timer_pending
    jz .poll
    stc
.done:
    ret

transfer_bytes dw 0
physical_cyl db 0xff
boot_unit db 0

; PTM timer 3: 19200 Hz / 8, 15 s, continuous, no IRQ.
; Explicitly acknowledge stale timeout. Preserve registers; pending returns ZF=1.
disk_timer_start:
    push ax
    push dx
    pushf
    cli
    mov dx,0xfd3e
    mov ax,0x9f8c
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

times 0x200-($-$$) db 0
