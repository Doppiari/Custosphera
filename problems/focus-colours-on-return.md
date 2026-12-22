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

Two holes were left, found by review and closed on 2026-12-22.

The painter read the compositor's lists of windows from a pipe and used only
the newest one of each read, because each list is whole. A workspace switch
there and back can put both lists in one read. The departure was then never
seen, the question asked before it stayed valid, and its old answer was
painted. Every complete list now counts, in order, before anything is painted;
one that a later list follows opens and closes nothing.

A broker that missed one question, during a switch from dev to services, left
the service remembering dev as written. Back on dev nothing had to be written,
so nobody asked the broker again, and the record said `keyboard-unavailable`
for the rest of the session. A failed question now forgets the colour like a
failed write, and a keyboard that could not be reached is asked again after
the usual wait even when no colour is waiting.

## Regression proof

The focus accent contract loses the broker reply just after the write in
`check_host_window_keyboard` and `check_covered`. It delays the old and new
answers across both orders of the reports in `check_answer_under_way` and
checks the colours actually written. `check_lists_in_one_read` gives the
painter's own loop the lists through a pipe: together, cut at three places and
with an unreadable one between.
`check_keyboard_status` and `check_covered` miss one question and go back
before the next one.

## Fullscreen ring

The shell used to read a single answer about the keyboard every fifteen
seconds. Three seconds after switching from a Host window to a guest,
the last positive reading could hide the ring while the keyboard still
showed Host grey. A replacement process using the same window address
could also inherit the previous guest's permission to hide the ring.

The shell now starts a new cue for a different surface, Machine or
network. At the end of the cue it waits for a record written since the cue
began that names all three. An unchanged report, such as a new title,
keeps the existing answer during the check. The fullscreen scenario tests
a delayed Host reading, a refused colour and a replacement at the same
address. It also checks the host's explanation for each of two refusals.
