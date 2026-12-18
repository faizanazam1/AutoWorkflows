"""How an outbound email left the service (spec "Email", ticket 01).

Each sender declares its own delivery, and the Email Node reports it in the Step output:
`smtp` (an SMTP server: an `smtp` Credential or the service's SMTP settings), `brevo` (the Brevo
HTTPS API), `resend` (the Resend HTTPS API, through a `resend` Credential) or `logged` (the console
sender: the message was written to the server log only).
"""

from typing import Literal

EmailDelivery = Literal["smtp", "brevo", "resend", "logged"]
