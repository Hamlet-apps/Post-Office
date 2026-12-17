"""Switchboard connections (Switchboard's docs/PROTOCOL.md).

Post Office is a Switchboard building: it publishes a manifest, runs the actions
Switchboard asks for and sends it events. Several Switchboards may be connected;
each has its own key, webhook secret and webhook address.
"""
import secrets

from django.db import models
from django.utils import timezone

from core.fields import EncryptedTextField
from core.models import PublicIdMixin, TimeStamped, hash_key

KEY_PREFIX = "sbk_"


class Connection(TimeStamped, PublicIdMixin):
    """One Switchboard that may call Post Office and gets its events."""

    PUBLIC_PREFIX = "sb"
    CONNECTED, BROKEN, DISCONNECTED = "connected", "broken", "disconnected"
    STATUS_CHOICES = [(CONNECTED, "Connected"), (BROKEN, "Not answering"), (DISCONNECTED, "Disconnected")]

    name = models.CharField(max_length=160, blank=True)  # the Switchboard's organization name
    webhook_url = models.URLField(max_length=500)
    key_hash = models.CharField(max_length=64, blank=True, db_index=True)  # SHA-256 of the sbk_ key; never the key
    key_prefix = models.CharField(max_length=20, blank=True)
    webhook_secret = EncryptedTextField(blank=True)  # kept readable: events are signed with it
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=CONNECTED)
    connected_by = models.ForeignKey("core.TeamMember", null=True, blank=True, on_delete=models.SET_NULL)
    connected_at = models.DateTimeField(default=timezone.now)
    last_used_at = models.DateTimeField(null=True, blank=True)  # its last call to us
    last_delivery_at = models.DateTimeField(null=True, blank=True)  # the last event it accepted
    last_error = models.CharField(max_length=300, blank=True)

    class Meta:
        ordering = ["connected_at", "id"]

    def __str__(self):
        return self.name or self.host

    @property
    def host(self):
        return self.webhook_url.split("://", 1)[-1].split("/", 1)[0]

    @property
    def is_connected(self):
        return self.status == self.CONNECTED

    def issue_credentials(self):
        """A new key and webhook secret. Returns (key, secret); only the key's hash is kept."""
        key = KEY_PREFIX + secrets.token_urlsafe(32)
        secret = secrets.token_urlsafe(32)
        self.key_hash, self.key_prefix, self.webhook_secret = hash_key(key), key[:10], secret
        return key, secret

    def revoke(self):
        self.key_hash, self.key_prefix, self.webhook_secret, self.status = "", "", "", self.DISCONNECTED
        self.save(update_fields=["key_hash", "key_prefix", "webhook_secret", "status", "updated_at"])


class AuthCode(TimeStamped):
    """The one-time code of the handshake: single use, ten minutes. Only its hash is kept."""

    code_hash = models.CharField(max_length=64, unique=True)
    name = models.CharField(max_length=160, blank=True)
    callback_host = models.CharField(max_length=255, blank=True)  # the host the owner approved; events go only there
    approved_by = models.ForeignKey("core.TeamMember", null=True, on_delete=models.SET_NULL)
    expires_at = models.DateTimeField()
    used_at = models.DateTimeField(null=True, blank=True)


class Idempotency(models.Model):
    """(connection, Idempotency-Key) -> the answer given, so a repeated call is not done again.

    status 0 means the first call is still being worked on.
    """

    connection = models.ForeignKey(Connection, on_delete=models.CASCADE, related_name="idempotency")
    key = models.CharField(max_length=200)
    action = models.CharField(max_length=80)
    status = models.PositiveSmallIntegerField(default=0)
    body = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        unique_together = [("connection", "key")]


class Wait(TimeStamped):
    """A workflow step waiting for a person in a Telegram chat: a button to be pressed or a question answered.

    The answer is posted to resume_url (Switchboard's "Actions that wait").
    """

    MENU, QUESTION = "menu", "question"
    KIND_CHOICES = [(MENU, "Buttons"), (QUESTION, "Question")]
    STATE_CHOICES = [("open", "Waiting"), ("answered", "Answered"), ("superseded", "Superseded")]

    connection = models.ForeignKey(Connection, on_delete=models.CASCADE, related_name="waits")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES)
    log = models.ForeignKey("commands.CommandLog", on_delete=models.CASCADE, related_name="switchboard_waits")
    message = models.ForeignKey("commands.BotMessage", null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="switchboard_waits")
    resume_url = models.TextField()
    state = models.CharField(max_length=12, choices=STATE_CHOICES, default="open")
    expires_at = models.DateTimeField()
    answered_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [models.Index(fields=["state", "kind"])]


class Delivery(models.Model):
    """The delivery log: one row per event (or answer to a waiting step) per connection."""

    EVENT, COMMAND, RESUME = "event", "command", "resume"
    KIND_CHOICES = [(EVENT, "Event"), (COMMAND, "Telegram command"), (RESUME, "Answer to a waiting step")]
    STATUS_CHOICES = [("pending", "Waiting"), ("delivered", "Delivered"), ("failed", "Failed"), ("dropped", "Not needed any more")]

    connection = models.ForeignKey(Connection, on_delete=models.CASCADE, related_name="deliveries")
    kind = models.CharField(max_length=10, choices=KIND_CHOICES, default=EVENT)
    event_id = models.CharField(max_length=40, db_index=True)
    event_type = models.CharField(max_length=80)
    url = models.TextField(blank=True)  # empty: the connection's webhook address
    payload = models.JSONField(default=dict)
    wait = models.ForeignKey(Wait, null=True, blank=True, on_delete=models.SET_NULL, related_name="deliveries")
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default="pending")
    attempts = models.PositiveSmallIntegerField(default=0)
    http_status = models.PositiveSmallIntegerField(default=0)
    error = models.CharField(max_length=300, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at", "-id"]
        indexes = [models.Index(fields=["status", "next_attempt_at"])]
