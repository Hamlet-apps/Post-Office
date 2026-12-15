"""Can an address's domain receive email at all? Asked before an email goes out.

A mail server accepts almost anything when we hand it a message, and only later
sends a bounce notice back to the sender's inbox (channels/bounces.py reads
those). Some addresses can be ruled out before sending, from the domain's DNS:

- the domain does not exist (a typo like gmail.con);
- it publishes a "null MX" (RFC 7505: a single MX record pointing at "."), its
  way of saying it takes no email, as example.com does;
- it has no MX record and no address to fall back to.

A lookup that times out or fails for any other reason never stops an email:
only a clear answer does. Answers are cached for a day.
"""
import logging

from django.conf import settings
from django.core.cache import cache
from django.utils.translation import gettext as _

logger = logging.getLogger(__name__)

CACHE_KEY = "mx:{}"
CACHE_SECONDS = 24 * 3600
TIMEOUT = 5


def _lookup(domain):
    """(ok, reason) from DNS. ok is True when the domain may well take email."""
    import dns.exception
    import dns.resolver

    resolver = dns.resolver.Resolver()
    resolver.lifetime = TIMEOUT
    try:
        answer = resolver.resolve(domain, "MX")
    except dns.resolver.NXDOMAIN:
        return False, _("The address's domain, %(domain)s, does not exist") % {"domain": domain}
    except dns.resolver.NoAnswer:
        for kind in ("A", "AAAA"):  # no MX: mail goes to the domain's own address, if it has one
            try:
                resolver.resolve(domain, kind)
                return True, ""
            except dns.resolver.NoAnswer:
                continue
            except dns.exception.DNSException:
                return True, ""
        return False, _("The address's domain, %(domain)s, has no mail server") % {"domain": domain}
    except dns.exception.DNSException:
        logger.info("Could not look up the mail servers of %s", domain, exc_info=True)
        return True, ""  # no clear answer: send it and let the mail server decide
    exchanges = [str(record.exchange).rstrip(".") for record in answer]
    if exchanges and all(not name for name in exchanges):
        return False, _("The address's domain, %(domain)s, says it takes no email") % {"domain": domain}
    return True, ""


def can_receive(email):
    """(ok, reason) for an address: False only when its domain clearly takes no email."""
    if not getattr(settings, "EMAIL_DOMAIN_CHECK", True) or "@" not in (email or ""):
        return True, ""
    domain = email.rsplit("@", 1)[1].strip().lower().rstrip(".")
    if not domain:
        return True, ""
    key = CACHE_KEY.format(domain)
    found = cache.get(key)
    if found is None:
        found = _lookup(domain)
        cache.set(key, found, CACHE_SECONDS)
    return tuple(found)
