# A previous colour survived the return to a window

Status: reproduced and corrected in software. Hardware checks remain open.

## Keyboard

The broker can write the zones and lose its reply while checking them.
Starting on dev, a Host write with no reply left the service remembering
dev while the keyboard showed grey. Returning to dev then skipped the
write and dropped the grey's expiry. Losing the reply when restoring the
operator's colours at lock had the same effect after unlock.

The service now forgets the confirmed colour before sending the write.
The saved operator colours and the deadline for a possible Host grey
survive the missing reply. The service can correct the colour as soon as
the broker answers again, without waiting for another focus change.

## Border

The compositor reports focus and visible windows separately. While
Show networks was held, a window could leave the screen and return with
focus before the list caught up. Its old question was still valid and the
painter could apply an old Host or network answer first.

The painter now forgets the row's answers and outstanding questions on
departure. A new focus answer can safely arrive before the list. When
focus leaves a window already listed as hidden, its answer goes too.

## Regression proof

The focus accent contract loses the broker reply just after the write in
`check_host_window_keyboard` and `check_covered`. It delays the old and new
answers across both orders of the reports in `check_answer_under_way` and
checks the colours actually written.
