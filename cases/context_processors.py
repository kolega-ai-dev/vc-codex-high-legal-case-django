from .authz import is_firm_admin, is_staff_role, user_role


def navigation_context(request):
    user = getattr(request, "user", None)
    unread_count = 0
    if user and user.is_authenticated:
        unread_count = user.notifications.filter(read_at__isnull=True).count()
    return {
        "current_role": user_role(user) if user else None,
        "is_firm_admin_user": is_firm_admin(user) if user else False,
        "is_staff_role_user": is_staff_role(user) if user else False,
        "unread_notification_count": unread_count,
    }
