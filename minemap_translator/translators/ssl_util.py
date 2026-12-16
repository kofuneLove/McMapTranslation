from __future__ import annotations

import ssl


def build_ssl_context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    # Relax OpenSSL 3.x strict X509 check so Windows proxy/accelerator root CAs work cleanly
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_STRICT", 0)
    try:
        import certifi

        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:
        pass
    return ctx
