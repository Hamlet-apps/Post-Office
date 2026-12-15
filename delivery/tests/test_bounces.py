"""Emails that did not arrive: the domain check before sending, and bounce notices read from the sender's inbox."""
import datetime
from email.message import EmailMessage
from unittest import mock

import dns.resolver
import pytest
from django.urls import reverse
from django.utils import timezone

from channels import bounces, mx
from delivery import pipeline
from delivery.models import Message
from people.models import Person

from . import helpers as h

pytestmark = pytest.mark.django_db


@pytest.fixture
def newsletter(org):
    return h.make_list()


@pytest.fixture
def owner_client(org):
    from django.test import Client

    from core.models import TeamMember
    owner = TeamMember.objects.create_user("owner@maplegrove.example", "long password", role="owner", name="Andrew")
    client = Client()
    client.force_login(owner)
    return client


# --------------------------------------------------------------------------- before sending

class _MX:
    def __init__(self, exchange):
        self.exchange = exchange


def _resolver(answers):
    """A fake dns.resolver.Resolver: answers[(domain, kind)] is a list of records or an exception class."""
    class Fake:
        lifetime = 0

        def resolve(self, domain, kind):
            found = answers.get((domain, kind), dns.resolver.NoAnswer)
            if isinstance(found, type) and issubclass(found, Exception):
                raise found()
            return found
    return Fake


@pytest.mark.dns_check
@pytest.mark.parametrize("domain, answers, ok", [
    ("example.com", {("example.com", "MX"): [_MX(".")]}, False),               # null MX: takes no email
    ("gmail.con", {("gmail.con", "MX"): dns.resolver.NXDOMAIN}, False),        # no such domain
    ("bare.example", {("bare.example", "A"): []}, True),                       # no MX, but an address
    ("nothing.example", {}, False),                                            # no MX and no address
    ("gmail.com", {("gmail.com", "MX"): [_MX("gmail-smtp-in.l.google.com.")]}, True),
    ("slow.example", {("slow.example", "MX"): dns.resolver.LifetimeTimeout}, True),  # no clear answer: send it
])
def test_the_domain_check_only_stops_clear_answers(domain, answers, ok):
    from django.core.cache import cache
    cache.clear()
    with mock.patch("dns.resolver.Resolver", _resolver(answers)):
        assert mx.can_receive(f"someone@{domain}")[0] is ok


@pytest.mark.dns_check
def test_an_address_whose_domain_takes_no_email_fails_before_sending(newsletter, smtp):
    from django.core.cache import cache
    cache.clear()
    person = h.make_person("ines.duarte@example.com", "Ines")
    h.subscribe(person, newsletter)
    with mock.patch("dns.resolver.Resolver", _resolver({("example.com", "MX"): [_MX(".")]})):
        pipeline.send_campaign(h.make_campaign([newsletter], sender=h.make_sender()))
    message = Message.objects.get()
    person.refresh_from_db()
    assert smtp.sent == []
    assert message.state == "failed" and "takes no email" in message.error
    assert person.email_state == "bounced"


# --------------------------------------------------------------------------- bounce notices

def _notice(recipient, original_id, action="failed", status="5.1.1",
            diagnostic="smtp; 550 5.1.1 The email account that you tried to reach does not exist."):
    """A delivery status notification as Gmail writes it (RFC 3464)."""
    date = timezone.now().strftime("%a, %d %b %Y %H:%M:%S +0000")
    return f"""From: Mail Delivery Subsystem <mailer-daemon@googlemail.com>
To: news@maplegrove.example
Subject: Delivery Status Notification (Failure)
Date: {date}
MIME-Version: 1.0
Content-Type: multipart/report; report-type=delivery-status; boundary="BOUNDARY"

--BOUNDARY
Content-Type: text/plain; charset="UTF-8"

Address not found

Your message wasn't delivered to {recipient} because the address couldn't be found.

--BOUNDARY
Content-Type: message/delivery-status

Reporting-MTA: dns; googlemail.com
Arrival-Date: {date}

Final-Recipient: rfc822; {recipient}
Action: {action}
Status: {status}
Remote-MTA: dns; example.com
Diagnostic-Code: {diagnostic}
Last-Attempt-Date: {date}

--BOUNDARY
Content-Type: message/rfc822

From: Maple Grove News <news@maplegrove.example>
To: {recipient}
Subject: Winter coat drive
Message-ID: {original_id}

Hello

--BOUNDARY--
""".replace("\n", "\r\n").encode()


def _sent_message(newsletter, smtp, email="ines.duarte@example.com"):
    person = h.make_person(email, "Ines")
    h.subscribe(person, newsletter)
    pipeline.send_campaign(h.make_campaign([newsletter], sender=h.make_sender()))
    return Message.objects.get(person=person), person


def test_sent_emails_carry_their_token_in_the_message_id(newsletter, smtp):
    message, _person = _sent_message(newsletter, smtp)
    _to, mime = smtp.sent[0]
    assert f".po-{message.token}@" in mime["Message-ID"]


def test_a_bounce_notice_turns_the_email_into_did_not_arrive(newsletter, smtp):
    message, person = _sent_message(newsletter, smtp)
    _to, mime = smtp.sent[0]
    failures = bounces.parse(_notice(person.email, mime["Message-ID"]))
    assert failures == [{"recipient": person.email, "token": message.token,
                         "reason": "550 5.1.1 The email account that you tried to reach does not exist."}]
    assert bounces.apply(message.sender, failures[0], timezone.now())
    message.refresh_from_db()
    person.refresh_from_db()
    assert message.state == "failed" and "Did not arrive" in message.error and "does not exist" in message.error
    assert person.email_state == "bounced"


def test_a_delay_is_not_a_bounce():
    assert bounces.parse(_notice("ines@example.com", "<x@y>", action="delayed", status="4.4.1")) == []


def test_an_older_email_is_matched_by_address_and_time(newsletter, smtp):
    """Sent before Message-IDs carried the token: the latest email to that address in the three days before."""
    message, person = _sent_message(newsletter, smtp)
    failures = bounces.parse(_notice(person.email, "<CAB1234@mail.gmail.com>"))
    assert failures[0]["token"] == ""
    assert bounces.apply(message.sender, failures[0], timezone.now() + datetime.timedelta(minutes=5))
    message.refresh_from_db()
    assert message.state == "failed"
    # A notice from long after it was sent matches nothing.
    other, _p = _sent_message(newsletter, smtp, email="noor.h@example.com")
    late = dict(bounces.parse(_notice(other.person.email, "<old@mail.gmail.com>"))[0])
    assert not bounces.apply(other.sender, late, timezone.now() + datetime.timedelta(days=5))


class FakeIMAP:
    """Stands in for imaplib.IMAP4_SSL: an inbox of raw messages."""

    def __init__(self, inbox, password="secret"):
        self.inbox, self.password, self.selected, self.searched = inbox, password, None, ""

    def __call__(self, host, port, timeout=None):
        self.host = host
        return self

    def login(self, user, password):
        import imaplib
        if password != self.password:
            raise imaplib.IMAP4.error(b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)")

    def select(self, box, readonly=False):
        self.selected = (box, readonly)

    def search(self, charset, criteria):
        self.searched = criteria
        return "OK", [" ".join(str(n + 1) for n in range(len(self.inbox))).encode()]

    def fetch(self, num, what):
        assert "PEEK" in what  # never marks a message read
        return "OK", [(b"1 (BODY[] {1}", self.inbox[int(num) - 1]), b")"]

    def logout(self):
        pass


def test_check_reads_the_senders_inbox_and_the_button_shows_it(newsletter, smtp, owner_client):
    message, person = _sent_message(newsletter, smtp)
    sender = message.sender
    sender.kind, sender.imap_host = "smtp", "imap.maplegrove.example"
    sender.save()
    _to, mime = smtp.sent[0]
    ordinary = EmailMessage()
    ordinary["From"] = "olena@example.com"
    ordinary.set_content("Can I volunteer on Saturday?")
    fake = FakeIMAP([ordinary.as_bytes(), _notice(person.email, mime["Message-ID"])])
    with mock.patch("imaplib.IMAP4_SSL", fake):
        response = owner_client.post(reverse("channels:sender_bounces", args=[sender.public_id]), follow=True)
    assert fake.host == "imap.maplegrove.example" and fake.selected == ("INBOX", True)
    assert "1 email turned out not to have arrived" in response.content.decode()
    message.refresh_from_db()
    sender.refresh_from_db()
    assert message.state == "failed" and sender.bounces_checked_at and not sender.bounce_error

    # A wrong password is shown on the sender, not raised.
    with mock.patch("imaplib.IMAP4_SSL", FakeIMAP([], password="other")):
        assert bounces.check_all() == 0
    sender.refresh_from_db()
    assert "did not accept the password" in sender.bounce_error


def test_a_gmail_sender_reads_gmails_inbox():
    sender = h.make_sender(kind="gmail")
    assert bounces.imap_host(sender) == "imap.gmail.com"
    assert bounces.imap_host(h.make_sender(purpose="app")) == ""  # another server without an inbox set: unread
