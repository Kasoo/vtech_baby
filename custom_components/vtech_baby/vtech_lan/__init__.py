"""vtech_lan — LAN-local protocol library for VTech RM-series cameras (ThroughTek/TUTK Kalay).

No Home Assistant imports: usable and testable standalone. Specification: docs/vtech-lan-kit/docs/.

    from vtech_lan import link, LinkSession, ops, provision
    c = provision.provision(qr_text)        # the pairing QR's first camera -> uid, av_password, authkey
    s = LinkSession(link.load(), c.uid, c.authkey, c.av_password, plain=c.plain, on_push=print)
    s.connect(); s.get_params(); s.close()
"""
from . import ops, provision
from .errors import (
    AuthFailed,
    CapacityExceeded,
    MediaError,
    ProtocolError,
    RequestTimeout,
    SessionGone,
    Unreachable,
    UnsupportedHost,
    VtechError,
)
from .session import PARAMS_UPDATE, LinkSession, Push, SessionBase

__all__ = [
    "AuthFailed", "CapacityExceeded", "LinkSession", "MediaError", "PARAMS_UPDATE",
    "ProtocolError", "Push", "RequestTimeout", "SessionBase", "SessionGone", "Unreachable", "UnsupportedHost",
    "VtechError", "ops", "provision",
]
