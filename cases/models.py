import hashlib
import secrets
import uuid
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils import timezone


User = get_user_model()


class Role(models.TextChoices):
    FIRM_ADMIN = "firm_admin", "Firm admin"
    ATTORNEY = "attorney", "Attorney"
    PARALEGAL = "paralegal", "Paralegal"
    CLIENT = "client", "Client"


class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="profile")
    role = models.CharField(max_length=32, choices=Role.choices, default=Role.CLIENT)
    phone = models.CharField(max_length=40, blank=True)
    title = models.CharField(max_length=120, blank=True)
    timezone = models.CharField(max_length=64, default="Europe/London")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"{self.user.get_full_name() or self.user.username} ({self.get_role_display()})"


@receiver(post_save, sender=User)
def ensure_profile(sender, instance, created, **kwargs):
    if created:
        UserProfile.objects.create(user=instance)


class UserInvite(models.Model):
    email = models.EmailField()
    role = models.CharField(max_length=32, choices=Role.choices)
    invited_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="sent_invites")
    token = models.CharField(max_length=80, unique=True, default=secrets.token_urlsafe)
    expires_at = models.DateTimeField()
    accepted_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def is_open(self):
        return self.accepted_at is None and self.expires_at >= timezone.now()

    def __str__(self):
        return f"Invite for {self.email} ({self.role})"


class PracticeArea(models.Model):
    name = models.CharField(max_length=120, unique=True)
    description = models.TextField(blank=True)
    active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class RetentionSetting(models.Model):
    name = models.CharField(max_length=120, unique=True)
    practice_area = models.ForeignKey(
        PracticeArea, on_delete=models.SET_NULL, null=True, blank=True, related_name="retention_settings"
    )
    retention_years = models.PositiveIntegerField(default=7)
    legal_hold = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name}: {self.retention_years} years"


class Client(models.Model):
    class ClientType(models.TextChoices):
        PERSON = "person", "Person"
        ORGANIZATION = "organization", "Organization"

    class Status(models.TextChoices):
        PROSPECT = "prospect", "Prospect"
        ACTIVE = "active", "Active"
        INACTIVE = "inactive", "Inactive"
        CONFLICT_LOCKED = "conflict_locked", "Conflict locked"

    class ConflictStatus(models.TextChoices):
        NOT_CHECKED = "not_checked", "Not checked"
        CLEAR = "clear", "Clear"
        REVIEW_REQUIRED = "review_required", "Review required"
        CONFLICT_FOUND = "conflict_found", "Conflict found"

    name = models.CharField(max_length=180)
    client_type = models.CharField(max_length=32, choices=ClientType.choices)
    contact_email = models.EmailField()
    phone = models.CharField(max_length=40, blank=True)
    address = models.TextField(blank=True)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.PROSPECT)
    conflict_status = models.CharField(
        max_length=32, choices=ConflictStatus.choices, default=ConflictStatus.NOT_CHECKED
    )
    conflict_notes = models.TextField(blank=True)
    portal_user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="client_records")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]
        indexes = [
            models.Index(fields=["contact_email"]),
            models.Index(fields=["status", "conflict_status"]),
        ]

    def __str__(self):
        return self.name


class Matter(models.Model):
    class Status(models.TextChoices):
        INTAKE = "intake", "Intake"
        CONFLICT_REVIEW = "conflict_review", "Conflict review"
        OPEN = "open", "Open"
        ON_HOLD = "on_hold", "On hold"
        CLOSED = "closed", "Closed"
        ARCHIVED = "archived", "Archived"

    class Sensitivity(models.TextChoices):
        STANDARD = "standard", "Standard"
        CONFIDENTIAL = "confidential", "Confidential"
        HIGHLY_CONFIDENTIAL = "highly_confidential", "Highly confidential"

    ALLOWED_TRANSITIONS = {
        Status.INTAKE: {Status.CONFLICT_REVIEW, Status.OPEN, Status.CLOSED},
        Status.CONFLICT_REVIEW: {Status.INTAKE, Status.OPEN, Status.CLOSED},
        Status.OPEN: {Status.ON_HOLD, Status.CLOSED},
        Status.ON_HOLD: {Status.OPEN, Status.CLOSED},
        Status.CLOSED: {Status.ARCHIVED, Status.OPEN},
        Status.ARCHIVED: set(),
    }

    title = models.CharField(max_length=220)
    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="matters")
    practice_area = models.ForeignKey(PracticeArea, on_delete=models.PROTECT, related_name="matters")
    lead_attorney = models.ForeignKey(User, on_delete=models.PROTECT, related_name="attorney_matters")
    assigned_paralegal = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="paralegal_matters"
    )
    delegated_staff = models.ManyToManyField(User, blank=True, related_name="delegated_matters")
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.INTAKE)
    sensitivity = models.CharField(max_length=32, choices=Sensitivity.choices, default=Sensitivity.CONFIDENTIAL)
    description = models.TextField()
    intake_summary = models.TextField(blank=True)
    opened_on = models.DateField(null=True, blank=True)
    target_resolution_date = models.DateField(null=True, blank=True)
    closed_on = models.DateField(null=True, blank=True)
    archived_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [
            models.Index(fields=["status", "sensitivity"]),
            models.Index(fields=["target_resolution_date"]),
        ]

    @property
    def is_archived(self):
        return self.status == self.Status.ARCHIVED

    def clean(self):
        if self.lead_attorney_id and getattr(self.lead_attorney, "profile", None):
            if self.lead_attorney.profile.role not in {Role.ATTORNEY, Role.FIRM_ADMIN}:
                raise ValidationError({"lead_attorney": "Lead attorney must be an attorney or firm admin."})
        if self.assigned_paralegal_id and getattr(self.assigned_paralegal, "profile", None):
            if self.assigned_paralegal.profile.role != Role.PARALEGAL:
                raise ValidationError({"assigned_paralegal": "Assigned paralegal must have paralegal role."})
        if self.status == self.Status.OPEN and self.client.conflict_status == Client.ConflictStatus.CONFLICT_FOUND:
            raise ValidationError("Matter cannot be opened while a client conflict is unresolved.")

    def can_transition_to(self, new_status, allow_admin_override=False):
        if new_status == self.status:
            return True
        if allow_admin_override:
            if self.status == self.Status.ARCHIVED:
                return new_status in {self.Status.OPEN, self.Status.CLOSED}
            return new_status in set(self.Status.values)
        return new_status in self.ALLOWED_TRANSITIONS.get(self.status, set())

    def transition_to(self, new_status, *, allow_admin_override=False):
        if not self.can_transition_to(new_status, allow_admin_override=allow_admin_override):
            raise ValidationError(f"Cannot transition matter from {self.status} to {new_status}.")
        self.status = new_status
        today = timezone.localdate()
        if new_status == self.Status.OPEN and not self.opened_on:
            self.opened_on = today
        if new_status == self.Status.CLOSED and not self.closed_on:
            self.closed_on = today
        if new_status == self.Status.ARCHIVED and not self.archived_at:
            self.archived_at = timezone.now()

    def __str__(self):
        return f"{self.title} - {self.client.name}"


class Document(models.Model):
    class Category(models.TextChoices):
        PLEADING = "pleading", "Pleading"
        EVIDENCE = "evidence", "Evidence"
        CONTRACT = "contract", "Contract"
        CORRESPONDENCE = "correspondence", "Correspondence"
        CLIENT_UPLOAD = "client_upload", "Client upload"
        INTERNAL_RESEARCH = "internal_research", "Internal research"

    class Visibility(models.TextChoices):
        INTERNAL_ONLY = "internal_only", "Internal only"
        PRIVILEGED = "privileged", "Privileged"
        CLIENT_SHARED = "client_shared", "Client shared"
        PUBLIC_FILING = "public_filing", "Public filing"

    matter = models.ForeignKey(Matter, on_delete=models.CASCADE, related_name="documents")
    title = models.CharField(max_length=220)
    category = models.CharField(max_length=40, choices=Category.choices)
    visibility = models.CharField(max_length=40, choices=Visibility.choices, default=Visibility.INTERNAL_ONLY)
    tags = models.CharField(max_length=240, blank=True, help_text="Comma-separated tags")
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="created_documents")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        indexes = [models.Index(fields=["category", "visibility"])]

    def latest_version(self):
        return self.versions.order_by("-version_number").first()

    def __str__(self):
        return self.title


def document_upload_to(instance, filename):
    suffix = Path(filename).suffix[:20]
    safe_name = f"{uuid.uuid4().hex}{suffix}"
    return f"uploads/matter_{instance.document.matter_id}/document_{instance.document_id}/{safe_name}"


class DocumentVersion(models.Model):
    document = models.ForeignKey(Document, on_delete=models.CASCADE, related_name="versions")
    version_number = models.PositiveIntegerField()
    file = models.FileField(upload_to=document_upload_to)
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=120, blank=True)
    size = models.PositiveBigIntegerField(default=0)
    uploaded_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="uploaded_document_versions")
    notes = models.CharField(max_length=240, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-version_number"]
        unique_together = [("document", "version_number")]

    def __str__(self):
        return f"{self.document.title} v{self.version_number}"


class Task(models.Model):
    class Priority(models.TextChoices):
        LOW = "low", "Low"
        NORMAL = "normal", "Normal"
        HIGH = "high", "High"
        URGENT = "urgent", "Urgent"

    class Status(models.TextChoices):
        OPEN = "open", "Open"
        IN_PROGRESS = "in_progress", "In progress"
        BLOCKED = "blocked", "Blocked"
        COMPLETED = "completed", "Completed"
        CANCELLED = "cancelled", "Cancelled"

    matter = models.ForeignKey(Matter, on_delete=models.CASCADE, related_name="tasks")
    title = models.CharField(max_length=220)
    assignee = models.ForeignKey(User, on_delete=models.PROTECT, related_name="assigned_tasks")
    priority = models.CharField(max_length=20, choices=Priority.choices, default=Priority.NORMAL)
    status = models.CharField(max_length=32, choices=Status.choices, default=Status.OPEN)
    deadline = models.DateField()
    notes = models.TextField(blank=True)
    client_visible = models.BooleanField(default=False)
    created_by = models.ForeignKey(User, on_delete=models.PROTECT, related_name="created_tasks")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["deadline", "-priority"]
        indexes = [models.Index(fields=["status", "deadline", "priority"])]

    def __str__(self):
        return self.title


class Deadline(models.Model):
    class Status(models.TextChoices):
        UPCOMING = "upcoming", "Upcoming"
        COMPLETED = "completed", "Completed"
        MISSED = "missed", "Missed"

    matter = models.ForeignKey(Matter, on_delete=models.CASCADE, related_name="deadlines")
    title = models.CharField(max_length=220)
    due_date = models.DateField()
    reminder_days = models.PositiveIntegerField(default=7)
    responsible_user = models.ForeignKey(User, on_delete=models.PROTECT, related_name="responsible_deadlines")
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.UPCOMING)
    completed_at = models.DateTimeField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["due_date"]
        indexes = [models.Index(fields=["status", "due_date"])]

    @property
    def reminder_date(self):
        return self.due_date - timedelta(days=self.reminder_days)

    def mark_complete(self):
        self.status = self.Status.COMPLETED
        self.completed_at = timezone.now()

    def __str__(self):
        return f"{self.title} due {self.due_date}"


class PrivilegedNote(models.Model):
    matter = models.ForeignKey(Matter, on_delete=models.CASCADE, related_name="privileged_notes")
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name="privileged_notes")
    body = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"Privileged note on {self.matter_id} by {self.author_id}"


class ClientMessage(models.Model):
    class Status(models.TextChoices):
        DRAFT = "draft", "Draft"
        APPROVED = "approved", "Approved"
        SENT = "sent", "Sent"

    matter = models.ForeignKey(Matter, on_delete=models.CASCADE, related_name="client_messages")
    author = models.ForeignKey(User, on_delete=models.PROTECT, related_name="client_messages")
    body = models.TextField()
    status = models.CharField(max_length=20, choices=Status.choices, default=Status.DRAFT)
    approved_by = models.ForeignKey(
        User, on_delete=models.SET_NULL, null=True, blank=True, related_name="approved_client_messages"
    )
    approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    @property
    def client_visible(self):
        return self.status in {self.Status.APPROVED, self.Status.SENT}

    def approve(self, approver):
        self.status = self.Status.APPROVED
        self.approved_by = approver
        self.approved_at = timezone.now()

    def __str__(self):
        return f"Message on {self.matter_id} ({self.status})"


class AuditLog(models.Model):
    actor = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    action = models.CharField(max_length=80)
    object_type = models.CharField(max_length=80)
    object_id = models.CharField(max_length=80, blank=True)
    matter = models.ForeignKey(Matter, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs")
    client = models.ForeignKey(Client, on_delete=models.SET_NULL, null=True, blank=True, related_name="audit_logs")
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        indexes = [models.Index(fields=["action", "created_at"])]

    def __str__(self):
        return f"{self.action} {self.object_type}:{self.object_id}"


class Notification(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="notifications")
    title = models.CharField(max_length=160)
    body = models.TextField(blank=True)
    url = models.CharField(max_length=240, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def mark_read(self):
        self.read_at = timezone.now()
        self.save(update_fields=["read_at"])

    def __str__(self):
        return self.title


class APIKey(models.Model):
    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="api_keys")
    name = models.CharField(max_length=120)
    key_prefix = models.CharField(max_length=16, db_index=True)
    key_hash = models.CharField(max_length=64)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_used_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-created_at"]

    @classmethod
    def create_key(cls, *, owner, name):
        raw = f"lcm_{secrets.token_urlsafe(32)}"
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        key = cls.objects.create(owner=owner, name=name, key_prefix=raw[:12], key_hash=digest)
        return key, raw

    @classmethod
    def authenticate(cls, raw_key):
        if not raw_key or not raw_key.startswith("lcm_"):
            return None
        digest = hashlib.sha256(raw_key.encode("utf-8")).hexdigest()
        key = cls.objects.select_related("owner", "owner__profile").filter(
            key_prefix=raw_key[:12], key_hash=digest, active=True, owner__is_active=True
        ).first()
        if key:
            key.last_used_at = timezone.now()
            key.save(update_fields=["last_used_at"])
        return key

    def __str__(self):
        return f"{self.name} ({self.key_prefix}...)"


class IntegrationWebhook(models.Model):
    class EventType(models.TextChoices):
        MATTER_STATUS = "matter.status", "Matter status changed"
        DOCUMENT_SHARED = "document.shared", "Document shared"
        DEADLINE_REMINDER = "deadline.reminder", "Deadline reminder"

    owner = models.ForeignKey(User, on_delete=models.CASCADE, related_name="webhooks")
    name = models.CharField(max_length=120)
    event_type = models.CharField(max_length=40, choices=EventType.choices)
    target_url = models.URLField()
    secret = models.CharField(max_length=80, default=secrets.token_urlsafe)
    active = models.BooleanField(default=True)
    last_status = models.CharField(max_length=120, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.name} -> {self.event_type}"
