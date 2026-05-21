from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404

from .models import Client, Document, Matter, Role, Task


def user_role(user):
    if not user.is_authenticated:
        return None
    if user.is_superuser:
        return Role.FIRM_ADMIN
    profile = getattr(user, "profile", None)
    return profile.role if profile else None


def is_firm_admin(user):
    return user.is_authenticated and user.is_active and user_role(user) == Role.FIRM_ADMIN


def is_attorney(user):
    return user.is_authenticated and user.is_active and user_role(user) == Role.ATTORNEY


def is_paralegal(user):
    return user.is_authenticated and user.is_active and user_role(user) == Role.PARALEGAL


def is_client(user):
    return user.is_authenticated and user.is_active and user_role(user) == Role.CLIENT


def is_staff_role(user):
    return is_firm_admin(user) or is_attorney(user) or is_paralegal(user)


def require_role(user, roles):
    if not user.is_authenticated or not user.is_active or user_role(user) not in roles:
        raise PermissionDenied("You do not have access to this area.")


def client_queryset_for(user):
    if is_firm_admin(user):
        return Client.objects.all()
    if is_attorney(user):
        return Client.objects.filter(matters__lead_attorney=user).distinct()
    if is_paralegal(user):
        return Client.objects.filter(Q(matters__assigned_paralegal=user) | Q(matters__delegated_staff=user)).distinct()
    if is_client(user):
        return Client.objects.filter(portal_user=user)
    return Client.objects.none()


def matter_queryset_for(user):
    qs = Matter.objects.select_related("client", "practice_area", "lead_attorney", "assigned_paralegal")
    if is_firm_admin(user):
        return qs
    if is_attorney(user):
        return qs.filter(Q(lead_attorney=user) | Q(delegated_staff=user)).distinct()
    if is_paralegal(user):
        return qs.filter(Q(assigned_paralegal=user) | Q(delegated_staff=user)).distinct()
    if is_client(user):
        return qs.filter(client__portal_user=user)
    return qs.none()


def document_queryset_for(user):
    qs = Document.objects.select_related("matter", "matter__client", "created_by")
    if is_client(user):
        return qs.filter(
            matter__client__portal_user=user,
            visibility__in=[Document.Visibility.CLIENT_SHARED, Document.Visibility.PUBLIC_FILING],
        )
    return qs.filter(matter__in=matter_queryset_for(user))


def task_queryset_for(user):
    qs = Task.objects.select_related("matter", "matter__client", "assignee", "created_by")
    if is_client(user):
        return qs.filter(matter__client__portal_user=user, client_visible=True)
    return qs.filter(matter__in=matter_queryset_for(user))


def can_access_matter(user, matter):
    return matter_queryset_for(user).filter(pk=matter.pk).exists()


def can_edit_matter(user, matter):
    if is_firm_admin(user):
        return True
    return is_staff_role(user) and can_access_matter(user, matter) and not matter.is_archived


def can_manage_documents(user, matter):
    if is_firm_admin(user):
        return True
    return is_staff_role(user) and can_access_matter(user, matter) and not matter.is_archived


def can_client_upload(user, matter):
    return is_client(user) and can_access_matter(user, matter) and not matter.is_archived


def can_download_document(user, document):
    if is_firm_admin(user):
        return True
    if is_staff_role(user):
        return can_access_matter(user, document.matter)
    if is_client(user):
        return (
            document.matter.client.portal_user_id == user.id
            and document.visibility in {Document.Visibility.CLIENT_SHARED, Document.Visibility.PUBLIC_FILING}
        )
    return False


def can_view_privileged(user, matter):
    return is_staff_role(user) and can_access_matter(user, matter)


def get_matter_or_403(user, pk):
    matter = get_object_or_404(matter_queryset_for(user), pk=pk)
    return matter


def get_document_or_403(user, pk):
    document = get_object_or_404(document_queryset_for(user), pk=pk)
    return document
