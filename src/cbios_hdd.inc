; FM-11 whole-HDD MDC transport for CP/M-86 I:
; The MDC uses 256-byte records and the 8237 DMA2 channel.
; Logical sector = side-track * 32 + (CP/M record / 2).
; Binary-sector addressing avoids a 16-bit CHS cylinder limitation.

hdd_sense:
    push ax
    push bx
    push cx
    push dx
    call hdd_ready
    jc .bad
    mov dx,0xfdc2
    mov al,0x20               ; physical drive 0, DMA channel 2
    out dx,al
    mov dx,0xfdc0
    mov al,0x14               ; SENSE (2-byte parameters)
    out dx,al
    mov dx,0xfdc1
    xor al,al
    out dx,al
    out dx,al
    call hdd_wait
    jnc .sense_ok
    jmp .bad
.sense_ok:
    mov al,[hdd_result+4]     ; model type code
    mov bx,hdd_models
.find:
    cmp byte [bx],0
    je .bad
    cmp al,[bx]
    je .found
    add bx,4
    jmp short .find
.found:
    mov ax,[bx+2]            ; cylinders
    mov bl,[bx+1]            ; heads
    xor bh,bh
    mul bx
    mov [hdd_total_tracks],ax
    sub ax,bx                 ; remove reserved cylinder
    shr ax,1                  ; two head-tracks per 16-KiB block
    dec ax
    mov [dpb_hdd+5],ax       ; DSM
    mov [dpb_hdd+13],bx      ; OFF = first cylinder in head-tracks
    ; Enter binary LBA mode, avoiding CHS arithmetic in I/O path.
    call hdd_ready
    jc .bad
    mov dx,0xfdc0
    mov al,0x11              ; SET CMASK
    out dx,al
    mov dx,0xfdc1
    mov al,0x70              ; binary sector addressing
    out dx,al
    xor al,al
    out dx,al
    call hdd_wait
    jmp .done
.bad:
    stc
.done:
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; Wait until result phase, fetch all ten result bytes.
hdd_wait:
    push bx
    push cx
    push dx
    mov dx,0xfdc0
    mov cx,0xffff
.poll:
    in al,dx
    test al,0x40
    jnz .ready
    loop .poll
    jmp .fail
.ready:
    mov dx,0xfdc1
    mov bx,hdd_result
    mov cx,10
.fetch:
    in al,dx
    mov [bx],al
    inc bx
    loop .fetch
    test byte [hdd_result],0x80
    jnz .fail
    clc
    jmp .done
.fail:
    stc
.done:
    pop dx
    pop cx
    pop bx
    ret

; Wait (bounded) until the MDC accepts a new command, draining any
; stale result phase left behind by a timed-out command. Without
; this, a late result could be read as the next command's result;
; SENSE would then misread it as a model code. The bound matches
; fdc_wait_idle so spin-up and internal retries can finish and be
; drained instead of failing the operation. Preserve BX/CX/DX;
; CF=1 if the controller never becomes command-ready.
hdd_ready:
    push bx
    push cx
    push dx
    mov bx,64
.outer:
    mov dx,0xfdc0
    mov cx,0xffff
.poll:
    in al,dx
    test al,0x40            ; stale result phase pending?
    jnz .drain
    test al,0x80            ; command-ready?
    jnz .ready
    loop .poll
    dec bx
    jnz .outer
    stc
    jmp short .done
.drain:
    mov dx,0xfdc1
    mov cx,10
.drain_loop:
    in al,dx
    loop .drain_loop
    dec bx                  ; a stuck result bit stays bounded
    jnz .outer
    stc
    jmp short .done
.ready:
    clc
.done:
    pop dx
    pop cx
    pop bx
    ret

hdd_read:
    mov byte [hdd_rw],0
    jmp hdd_transfer
hdd_write:
    mov byte [hdd_rw],1

; AL, BX, CX, DX, SI, DI and BP preserved. DS=CS on entry.
; The sector bounce buffer is fdc2d_buffer (256 bytes), DMA-safe at
; the resident 0400h segment. CF indicates success/failure.
hdd_transfer:
    push ax
    push bx
    push cx
    mov ax,cs
    mov bx,fdc2d_buffer
    mov cl,1
    call hdd_transfer_buffer
    pop cx
    pop bx
    pop ax
    ret

; AX=DMA segment, BX=offset, CL=number of 256-byte records (1..32).
; Direct transfer from cache; retry policy identical to single sector.
hdd_write_run:
    mov byte [hdd_rw],1
hdd_transfer_buffer:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push bp
    or cl,cl
    jnz .count_nonzero
    jmp .bad
.count_nonzero:
    cmp cl,32
    jbe .count_ok
    jmp .bad
.count_ok:
    mov byte [hdd_count+1],cl
    ; Compute physical DMA address before LBA; no saved seg/off needed.
    mov di,bx
    call dma_linear
    mov bx,[hdd_count]
    dec bx
    add bx,ax
    jnc .dma_low_ok
    jmp .bad
.dma_low_ok:
    cmp dx,15
    jbe .dma_bank_ok
    jmp .bad
.dma_bank_ok:
    mov si,ax
    mov di,dx
    ; DWORD LBA = track * 32 + (record >> 1)
    mov ax,[cur_track]
    mov bx,32
    mul bx
    mov cx,[cur_sector]
    shr cx,1
    add ax,cx
    adc dx,0
    mov [hdd_lba_lo],ax
    mov [hdd_lba_hi],dx
    mov bh,0x46
    cmp byte [hdd_rw],0
    je .mode_ready
    mov bh,0x4a
.mode_ready:
    call disk_retry
    jmp .return

.attempt:
    call dma_mask
    call hdd_ready
    jnc .command_ready
    mov byte [disk_attempts],1 ; still busy: do not repeat the long wait
    stc
    ret
.command_ready:
    mov ax,[hdd_count]
    dec ax
    call dma_program

    mov dx,0xfdc2
    mov al,0x20             ; one physical drive, DMA2
    out dx,al
    call dma_unmask

    mov dx,0xfdc0
    mov al,0x22             ; READ
    cmp byte [hdd_rw],0
    je .command
    mov al,0x23             ; WRITE
.command:
    out dx,al
    mov dx,0xfdc1
    xor al,al
    out dx,al               ; drive 0
    out dx,al               ; reserved
    mov ax,[hdd_lba_hi]
    mov al,ah
    out dx,al               ; LBA bits 31..24
    mov ax,[hdd_lba_hi]
    out dx,al               ; LBA bits 23..16
    mov ax,[hdd_lba_lo]
    mov al,ah
    out dx,al               ; LBA bits 15..8
    mov ax,[hdd_lba_lo]
    out dx,al               ; LBA bits 7..0
    mov al,[hdd_count+1]
    out dx,al               ; transfer length high byte
    xor al,al
    out dx,al

    call hdd_wait
    jc .transfer_fail
    call dma_terminal
    jz .no_tc
    clc
    ret
.transfer_fail:
    call dma_mask
.no_tc:
    stc
    ret
.bad:
    stc
.return:
    pop bp
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; MDC model, heads, cylinders. Same geometry as the 6809 implementation.
hdd_models:
    db 0x04,4
    dw 157
    db 0x08,2
    dw 315
    db 0x05,6
    dw 157
    db 0x09,4
    dw 315
    db 0x0a,6
    dw 315
    db 0x0c,8
    dw 315
    db 0x14,4
    dw 747
    db 0x15,7
    dw 747
    db 0x16,11
    dw 747
    db 0

hdd_total_tracks dw 0
hdd_count dw 0
hdd_rw db 0
hdd_lba_lo dw 0
hdd_lba_hi dw 0
hdd_result: times 10 db 0
