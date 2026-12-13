# 11. An email proves little about its sender

**Status:** accepted

**Context.** Anyone can write any sender address, and not every mail server checks it. Still, people expect to answer
by email.

**Decision.** The sender address is enough for what a customer could do in the portal: opening a request, and adding to
one they can see. It is never enough for the rights of staff. Staff are recognised only when they answer an email
that was sent to them, because its message ID cannot be guessed. Even then, the answer is an internal note unless the mailbox
allows public replies. What comes from anyone else on a ticket becomes an internal note.

**Consequences**
- A forged email can add text to a customer's request. It cannot change settings, read anything or speak for staff.
- Confirmations never repeat the text of the request, because they may go to someone whose address was forged.
- Staff who write to the support address from scratch are treated like anyone else.
- Organisations should still let their mail server refuse forged senders (SPF, DKIM and DMARC).
