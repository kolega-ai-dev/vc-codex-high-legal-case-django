import csv
from io import TextIOWrapper

from django import forms
from django.contrib.auth import get_user_model
from django.contrib.auth.forms import UserCreationForm
from django.core.exceptions import ValidationError
from django.utils import timezone

from .models import (
    APIKey,
    Client,
    ClientMessage,
    Deadline,
    Document,
    IntegrationWebhook,
    Matter,
    PracticeArea,
    PrivilegedNote,
    RetentionSetting,
    Role,
    Task,
    UserInvite,
)


User = get_user_model()


ALLOWED_UPLOAD_EXTENSIONS = {
    ".pdf",
    ".doc",
    ".docx",
    ".txt",
    ".csv",
    ".png",
    ".jpg",
    ".jpeg",
}


class DateInput(forms.DateInput):
    input_type = "date"


class InviteForm(forms.ModelForm):
    class Meta:
        model = UserInvite
        fields = ["email", "role", "expires_at"]
        widgets = {"expires_at": forms.DateTimeInput(attrs={"type": "datetime-local"})}


class AcceptInviteForm(UserCreationForm):
    first_name = forms.CharField(max_length=150)
    last_name = forms.CharField(max_length=150)

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "first_name", "last_name", "password1", "password2")


class ProfileForm(forms.ModelForm):
    first_name = forms.CharField(max_length=150, required=False)
    last_name = forms.CharField(max_length=150, required=False)
    email = forms.EmailField()

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance:
            self.fields["first_name"].initial = self.instance.first_name
            self.fields["last_name"].initial = self.instance.last_name
            self.fields["email"].initial = self.instance.email


class UserAdminForm(forms.ModelForm):
    role = forms.ChoiceField(choices=Role.choices)
    is_active = forms.BooleanField(required=False, label="Account enabled")

    class Meta:
        model = User
        fields = ["first_name", "last_name", "email", "is_active", "role"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and hasattr(self.instance, "profile"):
            self.fields["role"].initial = self.instance.profile.role


class PracticeAreaForm(forms.ModelForm):
    class Meta:
        model = PracticeArea
        fields = ["name", "description", "active"]


class RetentionSettingForm(forms.ModelForm):
    class Meta:
        model = RetentionSetting
        fields = ["name", "practice_area", "retention_years", "legal_hold", "notes"]


class ClientForm(forms.ModelForm):
    class Meta:
        model = Client
        fields = [
            "name",
            "client_type",
            "contact_email",
            "phone",
            "address",
            "status",
            "conflict_status",
            "conflict_notes",
            "portal_user",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["portal_user"].queryset = User.objects.filter(profile__role=Role.CLIENT, is_active=True)
        self.fields["portal_user"].required = False


class MatterForm(forms.ModelForm):
    class Meta:
        model = Matter
        fields = [
            "title",
            "client",
            "practice_area",
            "lead_attorney",
            "assigned_paralegal",
            "delegated_staff",
            "status",
            "sensitivity",
            "description",
            "intake_summary",
            "target_resolution_date",
        ]
        widgets = {"target_resolution_date": DateInput()}

    def __init__(self, *args, **kwargs):
        allowed_clients = kwargs.pop("allowed_clients", None)
        super().__init__(*args, **kwargs)
        self.fields["lead_attorney"].queryset = User.objects.filter(
            profile__role__in=[Role.ATTORNEY, Role.FIRM_ADMIN], is_active=True
        )
        self.fields["assigned_paralegal"].queryset = User.objects.filter(profile__role=Role.PARALEGAL, is_active=True)
        self.fields["assigned_paralegal"].required = False
        self.fields["delegated_staff"].queryset = User.objects.filter(
            profile__role__in=[Role.ATTORNEY, Role.PARALEGAL], is_active=True
        )
        self.fields["delegated_staff"].required = False
        if allowed_clients is not None:
            self.fields["client"].queryset = allowed_clients


class DocumentForm(forms.ModelForm):
    class Meta:
        model = Document
        fields = ["title", "category", "visibility", "tags"]


class DocumentVersionUploadForm(forms.Form):
    file = forms.FileField()
    notes = forms.CharField(max_length=240, required=False)

    def clean_file(self):
        uploaded = self.cleaned_data["file"]
        if uploaded.size > 15 * 1024 * 1024:
            raise ValidationError("Files must be 15 MB or smaller.")
        extension = "." + uploaded.name.rsplit(".", 1)[-1].lower() if "." in uploaded.name else ""
        if extension not in ALLOWED_UPLOAD_EXTENSIONS:
            raise ValidationError("Unsupported file type.")
        return uploaded


class TaskForm(forms.ModelForm):
    class Meta:
        model = Task
        fields = ["title", "assignee", "priority", "status", "deadline", "client_visible", "notes"]
        widgets = {"deadline": DateInput()}

    def __init__(self, *args, **kwargs):
        matter = kwargs.pop("matter", None)
        super().__init__(*args, **kwargs)
        staff_roles = [Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL]
        self.fields["assignee"].queryset = User.objects.filter(profile__role__in=staff_roles, is_active=True)
        if matter:
            ids = [matter.lead_attorney_id]
            if matter.assigned_paralegal_id:
                ids.append(matter.assigned_paralegal_id)
            ids.extend(matter.delegated_staff.values_list("id", flat=True))
            self.fields["assignee"].queryset = self.fields["assignee"].queryset.filter(id__in=ids)


class DeadlineForm(forms.ModelForm):
    class Meta:
        model = Deadline
        fields = ["title", "due_date", "reminder_days", "responsible_user", "status", "notes"]
        widgets = {"due_date": DateInput()}

    def __init__(self, *args, **kwargs):
        matter = kwargs.pop("matter", None)
        super().__init__(*args, **kwargs)
        self.fields["responsible_user"].queryset = User.objects.filter(
            profile__role__in=[Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL], is_active=True
        )
        if matter:
            ids = [matter.lead_attorney_id]
            if matter.assigned_paralegal_id:
                ids.append(matter.assigned_paralegal_id)
            ids.extend(matter.delegated_staff.values_list("id", flat=True))
            self.fields["responsible_user"].queryset = self.fields["responsible_user"].queryset.filter(id__in=ids)


class PrivilegedNoteForm(forms.ModelForm):
    class Meta:
        model = PrivilegedNote
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4})}


class ClientMessageForm(forms.ModelForm):
    class Meta:
        model = ClientMessage
        fields = ["body"]
        widgets = {"body": forms.Textarea(attrs={"rows": 4})}


class CSVImportForm(forms.Form):
    import_type = forms.ChoiceField(choices=[("clients", "Clients"), ("matters", "Matters")])
    csv_file = forms.FileField()

    def clean_csv_file(self):
        uploaded = self.cleaned_data["csv_file"]
        if uploaded.size > 2 * 1024 * 1024:
            raise ValidationError("CSV file must be 2 MB or smaller.")
        if not uploaded.name.lower().endswith(".csv"):
            raise ValidationError("Upload a .csv file.")
        return uploaded

    def rows(self):
        uploaded = self.cleaned_data["csv_file"]
        uploaded.seek(0)
        wrapper = TextIOWrapper(uploaded.file, encoding="utf-8-sig", newline="")
        return list(csv.DictReader(wrapper))


class ReportFilterForm(forms.Form):
    status = forms.ChoiceField(required=False, choices=[("", "Any status")] + list(Matter.Status.choices))
    start = forms.DateField(required=False, widget=DateInput())
    end = forms.DateField(required=False, widget=DateInput())


class APIKeyForm(forms.ModelForm):
    class Meta:
        model = APIKey
        fields = ["name"]


class WebhookForm(forms.ModelForm):
    class Meta:
        model = IntegrationWebhook
        fields = ["name", "event_type", "target_url", "active"]


class SearchForm(forms.Form):
    q = forms.CharField(required=False, label="Search")
    record_type = forms.ChoiceField(
        required=False,
        choices=[
            ("all", "All"),
            ("matters", "Matters"),
            ("clients", "Clients"),
            ("tasks", "Tasks"),
            ("documents", "Documents"),
            ("deadlines", "Deadlines"),
        ],
    )
    status = forms.CharField(required=False)
    user = forms.ModelChoiceField(required=False, queryset=User.objects.none())
    start = forms.DateField(required=False, widget=DateInput())
    end = forms.DateField(required=False, widget=DateInput())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["user"].queryset = User.objects.filter(is_active=True).order_by("first_name", "username")
