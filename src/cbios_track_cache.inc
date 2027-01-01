; FM-11 CP/M-86 track cache: two 8 KiB windows in reserved upper RAM.
; Each window stores one physical side/head-track (up to 32 x 256 or 8 x 1024).
; Lazy sector fill; valid/dirty 32-bit masks per window; write-back.
; DS=CS on entry; fdc2d_buffer is the bounce buffer, and cache write-back
; may use direct DMA when the physical run fits within a DMA bank.
;
; The two windows are removed from the TOP of the MRT TPA during INIT,
; leaving >=77 KiB TPA on a 128 KiB machine. Only the resident
; metadata is in the fixed 1900h BIOS image.
cache_init:
    mov ax,[mrt_tpa_len]
    sub ax,0x0400               ; reserve 16 KiB = 0400h paragraphs
    mov [mrt_tpa_len],ax
    add ax,[mrt_tpa_start]       ; account for low disk workspace
    mov [cache_segments],ax
    add ax,0x0200               ; second 8 KiB window
    mov [cache_segments+2],ax
    ; Clear cache_used/cache_next and both contiguous 32-bit bitmaps.
    ; Preserve the registers returned by the original cold-init routine.
    push ax
    push cx
    push di
    push es
    push ds
    pop es
    mov ax,0
    mov [cache_used],ax
    mov di,cache_valid
    mov cx,8
    cld
    rep stosw
    pop es
    pop di
    pop cx
    pop ax
    jmp fdc_forget_all

; Cache-wide invalidate is only safe once all dirty data was flushed.
cache_invalidate:
    mov byte [cache_used],0
    jmp fdc_forget_all

; Map SI=window (0/1), BX=physical sector (0..31) to
; DI=bitmap word offset (0,2,4,6), AX=single bit mask.
; Changes AX/CX/DI, preserves BX and SI.
cache_bit:
    mov di,si
    shl di,1
    shl di,1
    mov ax,bx
    cmp ax,16
    jb .low
    add di,2
    sub ax,16
.low:
    mov cl,al
    mov ax,1
    shl ax,cl
    ret

; Select matching drive + logical side-track, otherwise evict one of
; the two windows. Dirty victim must be flushed successfully first.
; Returns SI=window and CF=0 or CF=1 on failed victim flush.
cache_select:
    push ax
    push bx
    push cx
    push dx
    xor si,si
.search:
    mov al,1
    mov cx,si
    shl al,cl
    test byte [cache_used],al
    jz .next
    mov al,[cur_disk]
    cmp al,[cache_drive+si]
    jne .next
    mov bx,si
    shl bx,1
    mov ax,[cur_track]
    cmp ax,[cache_track+bx]
    je .found
.next:
    inc si
    cmp si,2
    jb .search
    ; Prefer an unused window; otherwise use round-robin victim.
    xor si,si
    test byte [cache_used],1
    jz .allocate
    inc si
    test byte [cache_used],2
    jz .allocate
    xor si,si
    mov al,[cache_next]
    xor ah,ah
    mov si,ax
    call cache_flush_window
    jc .failure
.allocate:
    mov bx,si
    shl bx,1
    mov al,[cur_disk]
    mov [cache_drive+si],al
    mov ax,[cur_track]
    mov [cache_track+bx],ax
    shl bx,1
    xor ax,ax
    mov [cache_valid+bx],ax
    mov [cache_valid+bx+2],ax
    mov [cache_dirty+bx],ax
    mov [cache_dirty+bx+2],ax
    mov ax,1
    mov cx,si
    shl al,cl
    or [cache_used],al
    mov ax,si
    xor al,1
    mov [cache_next],al
.found:
    mov [cache_slot],si
    clc
    jmp .done
.failure:
    stc
.done:
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; Ensure current physical sector is resident. A miss loads ONLY that
; physical sector; neither the rest of the track nor dirty data is lost.
; All caller registers except flags preserved.
cache_ensure:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    call cache_select
    jc .done
    call cache_record_index
    call cache_bit
    test [cache_valid+di],ax
    jnz .hit
    ; Hardware READ can fail; don't set valid bit on failure.
    call sector_physical_read
    jc .done
    call cache_copy_in       ; preserves AX/DI (the existing bit and word)
    or [cache_valid+di],ax
.hit:
    clc
.done:
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; Copy one physical sector between a cache window and the bounce buffer.
; SI=window, BX=physical sector; all caller registers preserved.
; Set the direction at entry and preserve it across offset calculation.
; The returned CF is that direction flag (in=0, out=1), not a result.
cache_copy_in:
    clc
    jmp short cache_copy_sector
cache_copy_out:
    stc
cache_copy_sector:
    push ax
    push cx
    push si
    push di
    push ds
    push es
    pushf
    call cache_sector_shift
    mov di,si
    shl di,1
    mov ax,[cache_segments+di]
    mov ds,ax
    mov si,bx
    shl si,cl
    mov ax,1
    dec cl
    shl ax,cl
    mov cx,ax
    mov di,fdc2d_buffer
    push cs
    pop es
    popf
    jc .copy                 ; cache -> bounce
    ; Bounce -> cache: exchange both ends of the transfer.
    push ds
    push es
    pop ds
    pop es
    xchg si,di
.copy:
    cld
    rep movsw
    pop es
    pop ds
    pop di
    pop si
    pop cx
    pop ax
    ret

; Mark the currently selected physical sector dirty after 128-byte
; record copy. No host I/O until directory commit / eviction / WBOOT.
cache_mark_dirty:
    push ax
    push bx
    push cx
    push si
    push di
    mov si,[cache_slot]
    call cache_record_index
    call cache_bit
    or [cache_dirty+di],ax
    pop di
    pop si
    pop cx
    pop bx
    pop ax
    ret

; Flush a single window, writing only dirty physical sectors.
; SI=window; preserves all registers except CF. Do not clear a dirty bit
; until its physical WRITE succeeds. On failure, retain window and dirty
; mask; further cache replacement returns an error instead of data loss.
cache_flush_window:
    push ax
    push bx
    push cx
    push dx
    push si
    push di
    push bp
    push ds
    push es
    ; A window has one drive/track. Save the caller's coordinates on
    ; the stack once, not in three global variables for every run.
    mov al,[cur_disk]
    push ax
    push word [cur_track]
    push word [cur_sector]
    mov al,[cache_drive+si]
    mov [cur_disk],al
    mov di,si
    shl di,1
    mov ax,[cache_track+di]
    mov [cur_track],ax
    xor bx,bx
.loop:
    call cache_bit
    test [cache_dirty+di],ax
    jz .next
    mov ax,bx
    call cache_sector_shift
    sub cl,7
    shl ax,cl
    mov [cur_sector],ax
    call cache_disk_run
    jc .fail
    ; Clear only after the complete run succeeded.
.clear_run:
    call cache_bit
    not ax
    and [cache_dirty+di],ax
    dec bp
    jz .next
    inc bx
    jmp short .clear_run
.next:
    inc bx
    cmp bx,32
    jae .all_done
    jmp .loop
.all_done:
    clc
    jmp .done
.fail:
    stc
.done:
    ; POP/MOV do not alter the result in CF.
    pop word [cur_sector]
    pop word [cur_track]
    pop ax
    mov [cur_disk],al
    pop es
    pop ds
    pop bp
    pop di
    pop si
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; SI=window, BX=first dirty sector. Return BP=run length, CF=result.
; Cache window is physically contiguous; restrict a run to a 64 KiB
; DMA bank and a maximum of 16 physical sectors. No bounce copy for
; direct disk transfers; only HDD writes can contain multiple sectors.
cache_disk_run:
    push bx
    mov bp,1
    mov dx,32
    cmp byte [cur_disk],8
    je .scan
    jmp .scanned            ; floppy: one physical sector per write
.scan:
    cmp bp,16
    jae .scanned
    inc bx
    cmp bx,dx
    jae .scanned
    call cache_bit
    test [cache_dirty+di],ax
    jz .scanned
    inc bp
    jmp short .scan
.scanned:
    pop bx
    mov di,si
    shl di,1
    mov ax,[cache_segments+di]
    push ax
    push bx
    mov di,bx
    call cache_sector_shift
    shl di,cl
    call dma_linear         ; DX:AX = physical address (DX dead here)
    neg ax
    jz .bank_ok
    call cache_sector_shift
    shr ax,cl
    cmp ax,bp
    jae .bank_ok
    mov bp,ax
.bank_ok:
    pop bx
    pop ax
    or bp,bp
    jz .bounce
    cmp byte [cur_disk],8
    jne .floppy
    push bx
    mov cl,8
    shl bx,cl
    mov cx,bp
    call hdd_write_run
    pop bx
    ret
.floppy:
    push bx
    push si
    call cache_sector_shift
    shl bx,cl
    mov di,bx
    call dma_linear
    cmp dx,15
    ja .bad_address
    mov [fdc_direct_addr],ax
    mov [fdc_direct_bank],dl
    mov byte [fdc_direct],1
    ; cur_track is side-track, cur_sector is a 128-byte record.
    call sector_floppy_chs
    mov al,[cur_disk]
    call fdc_write_direct
    mov byte [fdc_direct],0
    pop si
    pop bx
    ret
.bad_address:
    pop si
    pop bx
    stc
    ret
.bounce:
    mov bp,1
    call cache_copy_out
    call sector_physical_write
    ret

; Flush both windows, including pending data for other drives.
cache_flush_all:
    push si
    xor si,si
    call cache_flush_window
    jc .done
    inc si
    call cache_flush_window
.done:
    pop si
    ret

; Drive name and track identify each window. Per-window valid + dirty
; masks describe only the sectors touched in that physical track.
cache_segments dw 0,0
cache_drive db 0xff,0xff
cache_track dw 0xffff,0xffff
cache_used db 0
cache_next db 0
cache_slot dw 0
cache_valid dw 0,0,0,0
cache_dirty dw 0,0,0,0
cache_write_type db 0
%ifdef CBIOS_SELFTEST
cache_phys_reads dw 0
cache_phys_writes dw 0
%endif

; Common physical sector transport (256/1024 bytes). Preserve all caller registers;
; return CF from the actual hardware call. AH selects the read/write direction.
sector_physical_read:
    push ax
    xor ah,ah
%ifdef CBIOS_SELFTEST
    inc word [cache_phys_reads]
%endif
    jmp short sector_physical_io

sector_physical_write:
    push ax
    mov ah,1
%ifdef CBIOS_SELFTEST
    inc word [cache_phys_writes]
%endif
sector_physical_io:
    push bx
    push cx
    push dx
    mov al,[cur_disk]
    cmp al,8
    je .hdd
    call sector_floppy_chs
    test ah,ah
    jnz .fdc_write
    call fdc2d_read
    jmp short .done
.fdc_write:
    call fdc2d_write
    jmp short .done
.hdd:
    test ah,ah
    jnz .hdd_write
    call hdd_read
    jmp short .done
.hdd_write:
    call hdd_write
.done:
    pop dx
    pop cx
    pop bx
    pop ax
    ret

; Translate cur_track/cur_sector to CHS: CH=cylinder, DH=head,
; CL=physical sector. Clobbers BX/CX/DX.
sector_floppy_chs:
    mov bx,[cur_track]
    mov dx,bx
    and dl,1
    mov dh,dl
    shr bx,1
    mov ch,bl
    call cache_record_index
    mov cl,bl
    inc cl
    ret

; Return physical sector index from the 128-byte record index.
cache_record_index:
    mov bx,[cur_sector]
    shr bx,1
    cmp byte [cur_disk],4
    jb .done
    cmp byte [cur_disk],8
    jae .done
    shr bx,1
    shr bx,1
.done:
    ret

; CL = log2(physical sector bytes); DS must address BIOS.
cache_sector_shift:
    mov cl,8
    cmp byte [cur_disk],4
    jb .done
    cmp byte [cur_disk],8
    jae .done
    mov cl,10
.done:
    ret
