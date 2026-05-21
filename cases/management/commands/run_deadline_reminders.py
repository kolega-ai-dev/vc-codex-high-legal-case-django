from django.core.management.base import BaseCommand
from django.utils import timezone

from cases.models import AuditLog, Deadline, Notification


class Command(BaseCommand):
    help = "Process local deadline reminders and missed-deadline status updates."

    def handle(self, *args, **options):
        today = timezone.localdate()
        reminders = Deadline.objects.select_related("matter", "responsible_user").filter(
            status=Deadline.Status.UPCOMING,
            due_date__gte=today,
        )
        sent = 0
        for deadline in reminders:
            if deadline.reminder_date <= today:
                Notification.objects.create(
                    user=deadline.responsible_user,
                    title="Deadline reminder",
                    body=f"{deadline.title} is due on {deadline.due_date} for {deadline.matter.title}.",
                    url="/deadlines/",
                )
                AuditLog.objects.create(
                    action="deadline.reminder",
                    object_type="Deadline",
                    object_id=str(deadline.pk),
                    matter=deadline.matter,
                    client=deadline.matter.client,
                    metadata={"due_date": deadline.due_date.isoformat()},
                )
                sent += 1

        missed = Deadline.objects.filter(status=Deadline.Status.UPCOMING, due_date__lt=today).update(
            status=Deadline.Status.MISSED
        )
        self.stdout.write(self.style.SUCCESS(f"Processed reminders={sent}, marked_missed={missed}."))
