import csv
import json
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.forms import PasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .authz import (
    can_client_upload,
    can_download_document,
    can_edit_matter,
    can_manage_documents,
    can_view_privileged,
    client_queryset_for,
    document_queryset_for,
    get_document_or_403,
    get_matter_or_403,
    is_client,
    is_firm_admin,
    is_staff_role,
    matter_queryset_for,
    require_role,
    task_queryset_for,
    user_role,
)
from .forms import (
    APIKeyForm,
    AcceptInviteForm,
    CSVImportForm,
    ClientForm,
    ClientMessageForm,
    DeadlineForm,
    DocumentForm,
    DocumentVersionUploadForm,
    InviteForm,
    MatterForm,
    PracticeAreaForm,
    PrivilegedNoteForm,
    ProfileForm,
    ReportFilterForm,
    RetentionSettingForm,
    SearchForm,
    TaskForm,
    UserAdminForm,
    WebhookForm,
)
from .models import (
    APIKey,
    AuditLog,
    Client,
    ClientMessage,
    Deadline,
    Document,
    DocumentVersion,
    IntegrationWebhook,
    Matter,
    Notification,
    PracticeArea,
    PrivilegedNote,
    RetentionSetting,
    Role,
    Task,
    UserInvite,
)


User = get_user_model()


def entry(request):
    if request.user.is_authenticated:
        return redirect("dashboard")
    return redirect("login")


def _client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def audit(request, action, obj=None, *, matter=None, client=None, metadata=None):
    object_type = obj.__class__.__name__ if obj is not None else ""
    object_id = str(getattr(obj, "pk", "")) if obj is not None else ""
    if matter is None and hasattr(obj, "matter"):
        matter = obj.matter
    if client is None:
        if hasattr(obj, "client"):
            client = obj.client
        elif matter is not None:
            client = matter.client
    AuditLog.objects.create(
        actor=request.user if request.user.is_authenticated else None,
        action=action,
        object_type=object_type,
        object_id=object_id,
        matter=matter,
        client=client,
        ip_address=_client_ip(request),
        metadata=metadata or {},
    )


def notify(user, title, body="", url=""):
    if user and user.is_active:
        Notification.objects.create(user=user, title=title, body=body, url=url)


def _staff_for_matter(matter):
    users = [matter.lead_attorney]
    if matter.assigned_paralegal:
        users.append(matter.assigned_paralegal)
    users.extend(matter.delegated_staff.all())
    return {user.id: user for user in users}.values()


def _readonly_guard(request, matter):
    if matter.is_archived and not is_firm_admin(request.user):
        raise PermissionDenied("Archived matters are read-only for non-admin staff.")


def _next_version_number(document):
    latest = document.versions.order_by("-version_number").first()
    return (latest.version_number + 1) if latest else 1


def _save_document_version(document, uploaded, user, notes=""):
    return DocumentVersion.objects.create(
        document=document,
        version_number=_next_version_number(document),
        file=uploaded,
        original_filename=uploaded.name,
        content_type=getattr(uploaded, "content_type", ""),
        size=uploaded.size,
        uploaded_by=user,
        notes=notes,
    )


@login_required
def dashboard(request):
    role = user_role(request.user)
    today = timezone.localdate()
    matters = matter_queryset_for(request.user)
    tasks = task_queryset_for(request.user)
    documents = document_queryset_for(request.user)

    if role == Role.FIRM_ADMIN:
        context = {
            "matter_counts": Matter.objects.values("status").annotate(total=Count("id")).order_by("status"),
            "conflict_reviews": Matter.objects.filter(status=Matter.Status.CONFLICT_REVIEW)[:8],
            "recent_audits": AuditLog.objects.select_related("actor", "matter", "client")[:12],
            "deadline_alerts": Deadline.objects.filter(status=Deadline.Status.UPCOMING, due_date__lte=today + timedelta(days=14))[:10],
            "user_count": User.objects.count(),
        }
        return render(request, "cases/dashboard_admin.html", context)

    if role in {Role.ATTORNEY, Role.PARALEGAL}:
        context = {
            "assigned_matters": matters.exclude(status=Matter.Status.ARCHIVED)[:10],
            "urgent_deadlines": Deadline.objects.filter(
                matter__in=matters, status=Deadline.Status.UPCOMING, due_date__lte=today + timedelta(days=14)
            )[:10],
            "open_tasks": tasks.exclude(status__in=[Task.Status.COMPLETED, Task.Status.CANCELLED])[:12],
            "recent_documents": documents.prefetch_related("versions")[:8],
            "draft_messages": ClientMessage.objects.filter(matter__in=matters, status=ClientMessage.Status.DRAFT)[:10],
        }
        template = "cases/dashboard_attorney.html" if role == Role.ATTORNEY else "cases/dashboard_paralegal.html"
        return render(request, template, context)

    context = {
        "matters": matters.exclude(status=Matter.Status.ARCHIVED),
        "documents": documents[:10],
        "tasks": tasks.exclude(status__in=[Task.Status.COMPLETED, Task.Status.CANCELLED])[:10],
        "messages_list": ClientMessage.objects.filter(matter__in=matters, status__in=[ClientMessage.Status.APPROVED, ClientMessage.Status.SENT])[:10],
    }
    return render(request, "cases/dashboard_client.html", context)


@login_required
def profile(request):
    profile_form = ProfileForm(request.POST or None, instance=request.user)
    password_form = PasswordChangeForm(request.user, request.POST or None)
    if request.method == "POST":
        if "profile_submit" in request.POST and profile_form.is_valid():
            profile_form.save()
            messages.success(request, "Profile updated.")
            return redirect("profile")
        if "password_submit" in request.POST and password_form.is_valid():
            user = password_form.save()
            update_session_auth_hash(request, user)
            messages.success(request, "Password updated.")
            return redirect("profile")
    return render(request, "cases/profile.html", {"profile_form": profile_form, "password_form": password_form})


def accept_invite(request, token):
    invite = get_object_or_404(UserInvite, token=token)
    if not invite.is_open():
        return render(request, "cases/invite_closed.html", {"invite": invite})
    form = AcceptInviteForm(request.POST or None, initial={"username": invite.email.split("@")[0]})
    if request.method == "POST" and form.is_valid():
        user = form.save(commit=False)
        user.email = invite.email
        user.first_name = form.cleaned_data["first_name"]
        user.last_name = form.cleaned_data["last_name"]
        user.is_active = True
        user.save()
        user.profile.role = invite.role
        user.profile.save(update_fields=["role"])
        if invite.role == Role.CLIENT:
            Client.objects.filter(contact_email__iexact=invite.email, portal_user__isnull=True).update(portal_user=user)
        invite.accepted_at = timezone.now()
        invite.save(update_fields=["accepted_at"])
        login(request, user)
        messages.success(request, "Your account is ready.")
        return redirect("dashboard")
    return render(request, "cases/accept_invite.html", {"form": form, "invite": invite})


@login_required
def notifications(request):
    items = request.user.notifications.all()[:50]
    return render(request, "cases/notifications.html", {"items": items})


@login_required
@require_POST
def notification_read(request, pk):
    item = get_object_or_404(request.user.notifications, pk=pk)
    item.mark_read()
    return redirect(item.url or "notifications")


@login_required
def client_list(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL])
    clients = client_queryset_for(request.user)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    conflict = request.GET.get("conflict", "").strip()
    if q:
        clients = clients.filter(Q(name__icontains=q) | Q(contact_email__icontains=q) | Q(conflict_notes__icontains=q))
    if status:
        clients = clients.filter(status=status)
    if conflict:
        clients = clients.filter(conflict_status=conflict)
    return render(request, "cases/client_list.html", {"clients": clients, "q": q, "status": status, "conflict": conflict})


@login_required
def client_detail(request, pk):
    client = get_object_or_404(client_queryset_for(request.user), pk=pk)
    matters = matter_queryset_for(request.user).filter(client=client)
    return render(request, "cases/client_detail.html", {"client_record": client, "matters": matters})


@login_required
def client_create(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY])
    form = ClientForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        client = form.save()
        audit(request, "client.create", client)
        messages.success(request, "Client created.")
        return redirect("client_detail", pk=client.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": "New client"})


@login_required
def client_update(request, pk):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY])
    client = get_object_or_404(client_queryset_for(request.user), pk=pk)
    form = ClientForm(request.POST or None, instance=client)
    if request.method == "POST" and form.is_valid():
        client = form.save()
        audit(request, "client.update", client)
        messages.success(request, "Client updated.")
        return redirect("client_detail", pk=client.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": f"Edit {client.name}"})


@login_required
def matter_list(request):
    matters = matter_queryset_for(request.user)
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    practice = request.GET.get("practice_area", "").strip()
    user_id = request.GET.get("user", "").strip()
    if q:
        matters = matters.filter(Q(title__icontains=q) | Q(client__name__icontains=q) | Q(description__icontains=q))
    if status:
        matters = matters.filter(status=status)
    if practice:
        matters = matters.filter(practice_area_id=practice)
    if user_id and is_staff_role(request.user):
        matters = matters.filter(Q(lead_attorney_id=user_id) | Q(assigned_paralegal_id=user_id) | Q(delegated_staff__id=user_id))
    context = {
        "matters": matters.distinct(),
        "practice_areas": PracticeArea.objects.filter(active=True),
        "staff_users": User.objects.filter(profile__role__in=[Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL], is_active=True),
    }
    return render(request, "cases/matter_list.html", context)


@login_required
def matter_detail(request, pk):
    matter = get_matter_or_403(request.user, pk)
    staff_view = is_staff_role(request.user)
    documents = document_queryset_for(request.user).filter(matter=matter).prefetch_related("versions")
    tasks = task_queryset_for(request.user).filter(matter=matter)
    deadlines = matter.deadlines.all() if staff_view else matter.deadlines.filter(status__in=[Deadline.Status.UPCOMING, Deadline.Status.COMPLETED])
    notes = matter.privileged_notes.select_related("author") if can_view_privileged(request.user, matter) else []
    if staff_view:
        messages_qs = matter.client_messages.select_related("author", "approved_by")
    else:
        messages_qs = matter.client_messages.filter(status__in=[ClientMessage.Status.APPROVED, ClientMessage.Status.SENT]).select_related("author")
    context = {
        "matter": matter,
        "documents": documents,
        "tasks": tasks,
        "deadlines": deadlines,
        "notes_list": notes,
        "messages_list": messages_qs,
        "note_form": PrivilegedNoteForm(),
        "message_form": ClientMessageForm(),
        "audit_logs": matter.audit_logs.select_related("actor")[:20] if staff_view else [],
        "can_edit": can_edit_matter(request.user, matter),
        "can_manage_documents": can_manage_documents(request.user, matter),
        "can_client_upload": can_client_upload(request.user, matter),
    }
    return render(request, "cases/matter_detail.html", context)


@login_required
def matter_create(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY])
    form = MatterForm(request.POST or None, allowed_clients=client_queryset_for(request.user))
    if request.method == "POST" and form.is_valid():
        matter = form.save()
        audit(request, "matter.create", matter, matter=matter)
        notify(matter.lead_attorney, "New matter assigned", matter.title, reverse("matter_detail", args=[matter.pk]))
        if matter.assigned_paralegal:
            notify(matter.assigned_paralegal, "New matter assignment", matter.title, reverse("matter_detail", args=[matter.pk]))
        messages.success(request, "Matter created.")
        return redirect("matter_detail", pk=matter.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": "Open new matter"})


@login_required
def matter_update(request, pk):
    matter = get_matter_or_403(request.user, pk)
    if not can_edit_matter(request.user, matter):
        raise PermissionDenied("You cannot edit this matter.")
    form = MatterForm(request.POST or None, instance=matter, allowed_clients=client_queryset_for(request.user))
    if request.method == "POST" and form.is_valid():
        matter = form.save()
        audit(request, "matter.update", matter, matter=matter)
        messages.success(request, "Matter updated.")
        return redirect("matter_detail", pk=matter.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": f"Edit matter: {matter.title}"})


@login_required
@require_POST
def matter_status_update(request, pk):
    matter = get_matter_or_403(request.user, pk)
    if not can_edit_matter(request.user, matter):
        raise PermissionDenied("You cannot change this matter.")
    new_status = request.POST.get("status")
    try:
        old_status = matter.status
        matter.transition_to(new_status, allow_admin_override=is_firm_admin(request.user))
        matter.full_clean()
        matter.save()
    except ValidationError as exc:
        messages.error(request, "; ".join(exc.messages) if hasattr(exc, "messages") else str(exc))
        return redirect("matter_detail", pk=matter.pk)
    audit(request, "matter.status_change", matter, matter=matter, metadata={"from": old_status, "to": new_status})
    for user in _staff_for_matter(matter):
        if user.id != request.user.id:
            notify(user, "Matter status changed", f"{matter.title}: {old_status} to {new_status}", reverse("matter_detail", args=[matter.pk]))
    messages.success(request, "Matter status updated.")
    return redirect("matter_detail", pk=matter.pk)


@login_required
@require_POST
def add_privileged_note(request, pk):
    matter = get_matter_or_403(request.user, pk)
    if not can_view_privileged(request.user, matter):
        raise PermissionDenied("Privileged notes are staff-only.")
    _readonly_guard(request, matter)
    form = PrivilegedNoteForm(request.POST)
    if form.is_valid():
        note = form.save(commit=False)
        note.matter = matter
        note.author = request.user
        note.save()
        audit(request, "note.create", note, matter=matter)
        messages.success(request, "Privileged note added.")
    else:
        messages.error(request, "Note could not be saved.")
    return redirect("matter_detail", pk=matter.pk)


@login_required
@require_POST
def add_client_message(request, pk):
    matter = get_matter_or_403(request.user, pk)
    if not (is_staff_role(request.user) or is_client(request.user)):
        raise PermissionDenied("You cannot message on this matter.")
    if not is_client(request.user):
        _readonly_guard(request, matter)
    form = ClientMessageForm(request.POST)
    if form.is_valid():
        item = form.save(commit=False)
        item.matter = matter
        item.author = request.user
        if is_client(request.user):
            item.status = ClientMessage.Status.SENT
        elif request.POST.get("action") == "approve" and user_role(request.user) in {Role.ATTORNEY, Role.FIRM_ADMIN}:
            item.approve(request.user)
        else:
            item.status = ClientMessage.Status.DRAFT
        item.save()
        audit(request, "message.create", item, matter=matter, metadata={"status": item.status})
        if item.client_visible:
            notify(matter.client.portal_user, "New matter message", matter.title, reverse("matter_detail", args=[matter.pk]))
        else:
            notify(matter.lead_attorney, "Client message draft awaiting review", matter.title, reverse("matter_detail", args=[matter.pk]))
        messages.success(request, "Message saved.")
    else:
        messages.error(request, "Message could not be saved.")
    return redirect("matter_detail", pk=matter.pk)


@login_required
@require_POST
def approve_message(request, pk):
    message = get_object_or_404(ClientMessage.objects.select_related("matter", "matter__client"), pk=pk)
    matter = message.matter
    if not can_edit_matter(request.user, matter) or user_role(request.user) not in {Role.ATTORNEY, Role.FIRM_ADMIN}:
        raise PermissionDenied("Only attorneys or admins can approve messages.")
    _readonly_guard(request, matter)
    message.approve(request.user)
    message.save(update_fields=["status", "approved_by", "approved_at"])
    audit(request, "message.approve", message, matter=matter)
    notify(matter.client.portal_user, "New approved matter message", matter.title, reverse("matter_detail", args=[matter.pk]))
    messages.success(request, "Message approved for the client portal.")
    return redirect("matter_detail", pk=matter.pk)


@login_required
def document_detail(request, pk):
    document = get_document_or_403(request.user, pk)
    latest = document.latest_version()
    return render(
        request,
        "cases/document_detail.html",
        {
            "document": document,
            "latest": latest,
            "versions": document.versions.select_related("uploaded_by"),
            "share_form": DocumentForm(instance=document),
            "version_form": DocumentVersionUploadForm(),
            "can_manage": can_manage_documents(request.user, document.matter),
        },
    )


@login_required
def document_create(request, matter_pk):
    matter = get_matter_or_403(request.user, matter_pk)
    if not (can_manage_documents(request.user, matter) or can_client_upload(request.user, matter)):
        raise PermissionDenied("You cannot upload documents for this matter.")
    form = DocumentForm(request.POST or None)
    upload_form = DocumentVersionUploadForm(request.POST or None, request.FILES or None)
    if is_client(request.user):
        form.fields["category"].initial = Document.Category.CLIENT_UPLOAD
        form.fields["category"].disabled = True
        form.fields["visibility"].initial = Document.Visibility.CLIENT_SHARED
        form.fields["visibility"].disabled = True
    if request.method == "POST" and form.is_valid() and upload_form.is_valid():
        with transaction.atomic():
            document = form.save(commit=False)
            document.matter = matter
            document.created_by = request.user
            if is_client(request.user):
                document.category = Document.Category.CLIENT_UPLOAD
                document.visibility = Document.Visibility.CLIENT_SHARED
            document.save()
            version = _save_document_version(document, upload_form.cleaned_data["file"], request.user, upload_form.cleaned_data["notes"])
        action = "document.client_upload" if is_client(request.user) else "document.create"
        audit(request, action, document, matter=matter, metadata={"version": version.version_number, "visibility": document.visibility})
        for user in _staff_for_matter(matter):
            if user.id != request.user.id:
                notify(user, "Document uploaded", document.title, reverse("document_detail", args=[document.pk]))
        messages.success(request, "Document uploaded.")
        return redirect("document_detail", pk=document.pk)
    return render(request, "cases/document_form.html", {"form": form, "upload_form": upload_form, "matter": matter, "title": "Upload document"})


@login_required
@require_POST
def document_share_update(request, pk):
    document = get_document_or_403(request.user, pk)
    if not can_manage_documents(request.user, document.matter):
        raise PermissionDenied("You cannot change document sharing.")
    _readonly_guard(request, document.matter)
    form = DocumentForm(request.POST, instance=document)
    if form.is_valid():
        old_visibility = document.visibility
        document = form.save()
        audit(
            request,
            "document.sharing_change",
            document,
            matter=document.matter,
            metadata={"from": old_visibility, "to": document.visibility},
        )
        if document.visibility in {Document.Visibility.CLIENT_SHARED, Document.Visibility.PUBLIC_FILING}:
            notify(document.matter.client.portal_user, "Document shared", document.title, reverse("document_detail", args=[document.pk]))
        messages.success(request, "Document sharing updated.")
    else:
        messages.error(request, "Document sharing could not be updated.")
    return redirect("document_detail", pk=document.pk)


@login_required
@require_POST
def document_version_create(request, pk):
    document = get_document_or_403(request.user, pk)
    if not can_manage_documents(request.user, document.matter):
        raise PermissionDenied("You cannot add document versions.")
    _readonly_guard(request, document.matter)
    form = DocumentVersionUploadForm(request.POST, request.FILES)
    if form.is_valid():
        version = _save_document_version(document, form.cleaned_data["file"], request.user, form.cleaned_data["notes"])
        document.save(update_fields=["updated_at"])
        audit(request, "document.version_upload", version, matter=document.matter, metadata={"version": version.version_number})
        messages.success(request, "New document version uploaded.")
    else:
        messages.error(request, "Version upload failed.")
    return redirect("document_detail", pk=document.pk)


@login_required
def document_download(request, version_pk):
    version = get_object_or_404(DocumentVersion.objects.select_related("document", "document__matter", "document__matter__client"), pk=version_pk)
    document = version.document
    if not can_download_document(request.user, document):
        raise PermissionDenied("You cannot download this document.")
    if not version.file:
        raise Http404("File is unavailable.")
    audit(request, "document.download", document, matter=document.matter, metadata={"version": version.version_number})
    response = FileResponse(version.file.open("rb"), as_attachment=True, filename=version.original_filename)
    response["Content-Type"] = version.content_type or "application/octet-stream"
    return response


@login_required
def task_queue(request):
    tasks = task_queryset_for(request.user)
    status = request.GET.get("status", "").strip()
    assignee = request.GET.get("assignee", "").strip()
    if status:
        tasks = tasks.filter(status=status)
    if assignee and is_staff_role(request.user):
        tasks = tasks.filter(assignee_id=assignee)
    return render(
        request,
        "cases/task_queue.html",
        {
            "tasks": tasks,
            "staff_users": User.objects.filter(profile__role__in=[Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL], is_active=True),
        },
    )


@login_required
def task_create(request, matter_pk):
    matter = get_matter_or_403(request.user, matter_pk)
    if not can_edit_matter(request.user, matter):
        raise PermissionDenied("You cannot create tasks on this matter.")
    form = TaskForm(request.POST or None, matter=matter)
    if request.method == "POST" and form.is_valid():
        task = form.save(commit=False)
        task.matter = matter
        task.created_by = request.user
        task.save()
        audit(request, "task.create", task, matter=matter)
        notify(task.assignee, "Task assigned", task.title, reverse("matter_detail", args=[matter.pk]))
        messages.success(request, "Task created.")
        return redirect("matter_detail", pk=matter.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": f"New task for {matter.title}"})


@login_required
def task_update(request, pk):
    task = get_object_or_404(task_queryset_for(request.user), pk=pk)
    if not can_edit_matter(request.user, task.matter):
        raise PermissionDenied("You cannot edit this task.")
    form = TaskForm(request.POST or None, instance=task, matter=task.matter)
    if request.method == "POST" and form.is_valid():
        task = form.save()
        audit(request, "task.update", task, matter=task.matter)
        messages.success(request, "Task updated.")
        return redirect("matter_detail", pk=task.matter.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": f"Edit task: {task.title}"})


@login_required
@require_POST
def task_status_update(request, pk):
    task = get_object_or_404(task_queryset_for(request.user), pk=pk)
    if not can_edit_matter(request.user, task.matter):
        raise PermissionDenied("You cannot update this task.")
    old_status = task.status
    task.status = request.POST.get("status")
    task.full_clean()
    task.save(update_fields=["status", "updated_at"])
    audit(request, "task.status_change", task, matter=task.matter, metadata={"from": old_status, "to": task.status})
    messages.success(request, "Task status updated.")
    return redirect("task_queue")


@login_required
def deadline_calendar(request):
    matters = matter_queryset_for(request.user)
    deadlines = Deadline.objects.filter(matter__in=matters).select_related("matter", "responsible_user")
    status = request.GET.get("status", "").strip()
    start = request.GET.get("start", "").strip()
    end = request.GET.get("end", "").strip()
    if status:
        deadlines = deadlines.filter(status=status)
    if start:
        deadlines = deadlines.filter(due_date__gte=start)
    if end:
        deadlines = deadlines.filter(due_date__lte=end)
    return render(request, "cases/deadline_calendar.html", {"deadlines": deadlines})


@login_required
def deadline_create(request, matter_pk):
    matter = get_matter_or_403(request.user, matter_pk)
    if not can_edit_matter(request.user, matter):
        raise PermissionDenied("You cannot create deadlines on this matter.")
    form = DeadlineForm(request.POST or None, matter=matter)
    if request.method == "POST" and form.is_valid():
        deadline = form.save(commit=False)
        deadline.matter = matter
        deadline.save()
        audit(request, "deadline.create", deadline, matter=matter)
        notify(deadline.responsible_user, "Deadline assigned", deadline.title, reverse("deadline_calendar"))
        messages.success(request, "Deadline created.")
        return redirect("matter_detail", pk=matter.pk)
    return render(request, "cases/form_page.html", {"form": form, "title": f"New deadline for {matter.title}"})


@login_required
@require_POST
def deadline_complete(request, pk):
    deadline = get_object_or_404(Deadline.objects.filter(matter__in=matter_queryset_for(request.user)), pk=pk)
    if not can_edit_matter(request.user, deadline.matter):
        raise PermissionDenied("You cannot update this deadline.")
    deadline.mark_complete()
    deadline.save(update_fields=["status", "completed_at", "updated_at"])
    audit(request, "deadline.complete", deadline, matter=deadline.matter)
    messages.success(request, "Deadline completed.")
    return redirect("deadline_calendar")


@login_required
def search(request):
    form = SearchForm(request.GET or None)
    results = {"matters": [], "clients": [], "tasks": [], "documents": [], "deadlines": []}
    if form.is_valid():
        q = form.cleaned_data.get("q") or ""
        record_type = form.cleaned_data.get("record_type") or "all"
        status = form.cleaned_data.get("status") or ""
        selected_user = form.cleaned_data.get("user")
        start = form.cleaned_data.get("start")
        end = form.cleaned_data.get("end")
        if record_type in {"all", "matters"}:
            qs = matter_queryset_for(request.user)
            if q:
                qs = qs.filter(Q(title__icontains=q) | Q(client__name__icontains=q) | Q(description__icontains=q))
            if status:
                qs = qs.filter(status=status)
            if selected_user and is_staff_role(request.user):
                qs = qs.filter(Q(lead_attorney=selected_user) | Q(assigned_paralegal=selected_user) | Q(delegated_staff=selected_user))
            results["matters"] = qs.distinct()[:25]
        if record_type in {"all", "clients"} and is_staff_role(request.user):
            qs = client_queryset_for(request.user)
            if q:
                qs = qs.filter(Q(name__icontains=q) | Q(contact_email__icontains=q))
            if status:
                qs = qs.filter(status=status)
            results["clients"] = qs[:25]
        if record_type in {"all", "tasks"}:
            qs = task_queryset_for(request.user)
            if q:
                qs = qs.filter(Q(title__icontains=q) | Q(notes__icontains=q))
            if status:
                qs = qs.filter(status=status)
            if selected_user and is_staff_role(request.user):
                qs = qs.filter(assignee=selected_user)
            if start:
                qs = qs.filter(deadline__gte=start)
            if end:
                qs = qs.filter(deadline__lte=end)
            results["tasks"] = qs[:25]
        if record_type in {"all", "documents"}:
            qs = document_queryset_for(request.user)
            if q:
                qs = qs.filter(Q(title__icontains=q) | Q(tags__icontains=q))
            if status:
                qs = qs.filter(visibility=status)
            results["documents"] = qs[:25]
        if record_type in {"all", "deadlines"}:
            qs = Deadline.objects.filter(matter__in=matter_queryset_for(request.user))
            if q:
                qs = qs.filter(Q(title__icontains=q) | Q(notes__icontains=q))
            if status:
                qs = qs.filter(status=status)
            if selected_user and is_staff_role(request.user):
                qs = qs.filter(responsible_user=selected_user)
            if start:
                qs = qs.filter(due_date__gte=start)
            if end:
                qs = qs.filter(due_date__lte=end)
            results["deadlines"] = qs[:25]
    return render(request, "cases/search.html", {"form": form, "results": results})


def _csv_response(filename, headers, rows):
    response = HttpResponse(content_type="text/csv")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    writer = csv.writer(response)
    writer.writerow(headers)
    writer.writerows(rows)
    return response


@login_required
def export_matters(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL])
    form = ReportFilterForm(request.GET or None)
    qs = matter_queryset_for(request.user)
    if form.is_valid():
        if form.cleaned_data.get("status"):
            qs = qs.filter(status=form.cleaned_data["status"])
        if form.cleaned_data.get("start"):
            qs = qs.filter(created_at__date__gte=form.cleaned_data["start"])
        if form.cleaned_data.get("end"):
            qs = qs.filter(created_at__date__lte=form.cleaned_data["end"])
    rows = [
        [
            item.id,
            item.title,
            item.client.name,
            item.practice_area.name,
            item.lead_attorney.get_full_name() or item.lead_attorney.username,
            item.assigned_paralegal.get_full_name() if item.assigned_paralegal else "",
            item.status,
            item.sensitivity,
            item.target_resolution_date or "",
        ]
        for item in qs.select_related("client", "practice_area", "lead_attorney", "assigned_paralegal")
    ]
    audit(request, "export.matter_inventory", metadata={"rows": len(rows)})
    return _csv_response(
        "matter_inventory.csv",
        ["id", "title", "client", "practice_area", "lead_attorney", "assigned_paralegal", "status", "sensitivity", "target_date"],
        rows,
    )


@login_required
def export_deadlines(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL])
    qs = Deadline.objects.filter(matter__in=matter_queryset_for(request.user)).select_related("matter", "responsible_user")
    rows = [
        [
            item.id,
            item.matter.title,
            item.title,
            item.due_date,
            item.reminder_date,
            item.responsible_user.get_full_name() or item.responsible_user.username,
            item.status,
        ]
        for item in qs
    ]
    audit(request, "export.deadlines", metadata={"rows": len(rows)})
    return _csv_response(
        "deadline_report.csv",
        ["id", "matter", "deadline", "due_date", "reminder_date", "responsible_user", "status"],
        rows,
    )


@login_required
def export_documents(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY, Role.PARALEGAL])
    qs = document_queryset_for(request.user).select_related("matter", "matter__client")
    rows = [
        [
            item.id,
            item.matter.title,
            item.matter.client.name,
            item.title,
            item.category,
            item.visibility,
            item.versions.count(),
            item.tags,
        ]
        for item in qs
    ]
    audit(request, "export.document_inventory", metadata={"rows": len(rows)})
    return _csv_response(
        "document_inventory.csv",
        ["id", "matter", "client", "title", "category", "visibility", "version_count", "tags"],
        rows,
    )


@login_required
def admin_users(request):
    require_role(request.user, [Role.FIRM_ADMIN])
    invite_form = InviteForm(initial={"expires_at": timezone.now() + timedelta(days=7)})
    if request.method == "POST":
        invite_form = InviteForm(request.POST)
        if invite_form.is_valid():
            invite = invite_form.save(commit=False)
            invite.invited_by = request.user
            invite.save()
            audit(request, "user.invite", invite, metadata={"email": invite.email, "role": invite.role})
            messages.success(request, f"Invite created for {invite.email}.")
            return redirect("admin_users")
    users = User.objects.select_related("profile").order_by("profile__role", "email", "username")
    invites = UserInvite.objects.select_related("invited_by")[:25]
    return render(request, "cases/admin_users.html", {"users_list": users, "invite_form": invite_form, "invites": invites})


@login_required
def admin_user_edit(request, pk):
    require_role(request.user, [Role.FIRM_ADMIN])
    user = get_object_or_404(User.objects.select_related("profile"), pk=pk)
    form = UserAdminForm(request.POST or None, instance=user)
    if request.method == "POST" and form.is_valid():
        old_role = user.profile.role
        user = form.save()
        user.profile.role = form.cleaned_data["role"]
        user.profile.save(update_fields=["role"])
        audit(request, "user.update", user, metadata={"old_role": old_role, "new_role": user.profile.role, "is_active": user.is_active})
        messages.success(request, "User updated.")
        return redirect("admin_users")
    return render(request, "cases/form_page.html", {"form": form, "title": f"Edit user: {user.username}"})


@login_required
def admin_practice_areas(request):
    require_role(request.user, [Role.FIRM_ADMIN])
    form = PracticeAreaForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        area = form.save()
        audit(request, "practice_area.save", area)
        messages.success(request, "Practice area saved.")
        return redirect("admin_practice_areas")
    return render(request, "cases/admin_practice_areas.html", {"form": form, "areas": PracticeArea.objects.all()})


@login_required
def admin_retention(request):
    require_role(request.user, [Role.FIRM_ADMIN])
    form = RetentionSettingForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        setting = form.save(commit=False)
        setting.updated_by = request.user
        setting.save()
        audit(request, "retention.save", setting)
        messages.success(request, "Retention setting saved.")
        return redirect("admin_retention")
    return render(request, "cases/admin_retention.html", {"form": form, "settings_list": RetentionSetting.objects.select_related("practice_area")})


@login_required
def audit_log(request):
    require_role(request.user, [Role.FIRM_ADMIN])
    logs = AuditLog.objects.select_related("actor", "matter", "client")
    action = request.GET.get("action", "").strip()
    q = request.GET.get("q", "").strip()
    if action:
        logs = logs.filter(action__icontains=action)
    if q:
        logs = logs.filter(Q(object_type__icontains=q) | Q(object_id__icontains=q) | Q(matter__title__icontains=q) | Q(client__name__icontains=q))
    return render(request, "cases/audit_log.html", {"logs": logs[:200], "action": action, "q": q})


@login_required
def import_export(request):
    require_role(request.user, [Role.FIRM_ADMIN])
    form = CSVImportForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        rows = form.rows()
        created = _handle_import(request, form.cleaned_data["import_type"], rows)
        messages.success(request, f"Imported {created} {form.cleaned_data['import_type']} rows.")
        return redirect("import_export")
    return render(request, "cases/import_export.html", {"form": form})


def _handle_import(request, import_type, rows):
    created = 0
    if import_type == "clients":
        for row in rows:
            client, was_created = Client.objects.update_or_create(
                contact_email=row.get("contact_email") or row.get("email"),
                defaults={
                    "name": row.get("name", "").strip() or "Unnamed client",
                    "client_type": row.get("client_type", Client.ClientType.PERSON),
                    "phone": row.get("phone", ""),
                    "address": row.get("address", ""),
                    "status": row.get("status", Client.Status.PROSPECT),
                    "conflict_status": row.get("conflict_status", Client.ConflictStatus.NOT_CHECKED),
                    "conflict_notes": row.get("conflict_notes", ""),
                },
            )
            audit(request, "import.client", client)
            created += 1 if was_created else 0
        return created

    for row in rows:
        client = Client.objects.filter(contact_email__iexact=row.get("client_email", "")).first()
        area = PracticeArea.objects.filter(name__iexact=row.get("practice_area", "")).first()
        attorney = User.objects.filter(email__iexact=row.get("lead_attorney_email", ""), profile__role__in=[Role.ATTORNEY, Role.FIRM_ADMIN]).first()
        paralegal = User.objects.filter(email__iexact=row.get("assigned_paralegal_email", ""), profile__role=Role.PARALEGAL).first()
        if not (client and area and attorney):
            continue
        matter = Matter.objects.create(
            title=row.get("title", "").strip() or "Imported matter",
            client=client,
            practice_area=area,
            lead_attorney=attorney,
            assigned_paralegal=paralegal,
            status=row.get("status", Matter.Status.INTAKE),
            sensitivity=row.get("sensitivity", Matter.Sensitivity.CONFIDENTIAL),
            description=row.get("description", "Imported matter record."),
            target_resolution_date=row.get("deadline") or None,
        )
        audit(request, "import.matter", matter, matter=matter)
        created += 1
    return created


@login_required
def integrations(request):
    require_role(request.user, [Role.FIRM_ADMIN, Role.ATTORNEY])
    key_form = APIKeyForm()
    webhook_form = WebhookForm()
    raw_key = request.session.pop("new_api_key", None)
    if request.method == "POST" and request.POST.get("form_type") == "api_key":
        key_form = APIKeyForm(request.POST)
        if key_form.is_valid():
            key, raw = APIKey.create_key(owner=request.user, name=key_form.cleaned_data["name"])
            audit(request, "api_key.create", key)
            request.session["new_api_key"] = raw
            messages.success(request, "API key created. Store the displayed key now.")
            return redirect("integrations")
    if request.method == "POST" and request.POST.get("form_type") == "webhook":
        webhook_form = WebhookForm(request.POST)
        if webhook_form.is_valid():
            webhook = webhook_form.save(commit=False)
            webhook.owner = request.user
            webhook.last_status = "Configured locally; no external delivery attempted."
            webhook.save()
            audit(request, "webhook.create", webhook)
            messages.success(request, "Webhook configured.")
            return redirect("integrations")
    keys = request.user.api_keys.all()
    webhooks = request.user.webhooks.all()
    return render(
        request,
        "cases/integrations.html",
        {"key_form": key_form, "webhook_form": webhook_form, "keys": keys, "webhooks": webhooks, "raw_key": raw_key},
    )


@login_required
@require_POST
def revoke_api_key(request, pk):
    key = get_object_or_404(request.user.api_keys, pk=pk)
    key.active = False
    key.save(update_fields=["active"])
    audit(request, "api_key.revoke", key)
    messages.success(request, "API key revoked.")
    return redirect("integrations")


def _api_user(request):
    header = request.headers.get("X-API-Key", "")
    key = APIKey.authenticate(header)
    return key.owner if key else None


def api_matters(request):
    user = _api_user(request)
    if not user:
        return JsonResponse({"error": "valid X-API-Key header required"}, status=401)
    data = [
        {
            "id": matter.id,
            "title": matter.title,
            "client": matter.client.name,
            "status": matter.status,
            "practice_area": matter.practice_area.name,
            "target_resolution_date": matter.target_resolution_date.isoformat() if matter.target_resolution_date else None,
        }
        for matter in matter_queryset_for(user)[:100]
    ]
    return JsonResponse({"matters": data})


def api_matter_documents(request, pk):
    user = _api_user(request)
    if not user:
        return JsonResponse({"error": "valid X-API-Key header required"}, status=401)
    matter = get_object_or_404(matter_queryset_for(user), pk=pk)
    documents = document_queryset_for(user).filter(matter=matter)
    data = [
        {
            "id": doc.id,
            "title": doc.title,
            "category": doc.category,
            "visibility": doc.visibility,
            "versions": doc.versions.count(),
        }
        for doc in documents
    ]
    return JsonResponse({"matter": matter.id, "documents": data})
