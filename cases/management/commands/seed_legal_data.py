from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from cases.models import (
    AuditLog,
    Client,
    ClientMessage,
    Deadline,
    Document,
    DocumentVersion,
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
DEMO_PASSWORD = "DemoPass123!"


class Command(BaseCommand):
    help = "Seed realistic legal case management demo data."

    def add_arguments(self, parser):
        parser.add_argument("--reset", action="store_true", help="Delete existing app data before seeding.")

    @transaction.atomic
    def handle(self, *args, **options):
        if options["reset"]:
            self._reset()

        users = self._users()
        areas = self._practice_areas()
        clients = self._clients(users)
        matters = self._matters(users, areas, clients)
        documents = self._documents(users, matters)
        self._tasks(users, matters)
        self._deadlines(users, matters)
        self._notes_and_messages(users, matters)
        self._retention(users, areas)

        self.stdout.write(self.style.SUCCESS("Seed data created."))
        self.stdout.write("Demo credentials:")
        for username in ["admin", "attorney", "paralegal", "client"]:
            self.stdout.write(f"  {username} / {DEMO_PASSWORD}")
        self.stdout.write(
            f"Counts: clients={Client.objects.count()}, matters={Matter.objects.count()}, "
            f"documents={Document.objects.count()}, versions={DocumentVersion.objects.count()}, "
            f"tasks={Task.objects.count()}, deadlines={Deadline.objects.count()}, "
            f"notes={PrivilegedNote.objects.count()}, messages={ClientMessage.objects.count()}"
        )

    def _reset(self):
        for model in [
            AuditLog,
            Notification,
            UserInvite,
            ClientMessage,
            PrivilegedNote,
            Deadline,
            Task,
            DocumentVersion,
            Document,
            Matter,
            RetentionSetting,
            Client,
            PracticeArea,
        ]:
            model.objects.all().delete()
        User.objects.exclude(is_superuser=True).delete()

    def _make_user(self, username, email, role, first, last):
        user, _ = User.objects.update_or_create(
            username=username,
            defaults={"email": email, "first_name": first, "last_name": last, "is_active": True},
        )
        user.set_password(DEMO_PASSWORD)
        user.save()
        user.profile.role = role
        user.profile.title = role.replace("_", " ").title()
        user.profile.save()
        return user

    def _users(self):
        users = {
            "admin": self._make_user("admin", "admin@legalcase.local", Role.FIRM_ADMIN, "Avery", "Reed"),
            "attorney": self._make_user("attorney", "attorney@legalcase.local", Role.ATTORNEY, "Morgan", "Shaw"),
            "attorney2": self._make_user("attorney2", "attorney2@legalcase.local", Role.ATTORNEY, "Priya", "Nair"),
            "paralegal": self._make_user("paralegal", "paralegal@legalcase.local", Role.PARALEGAL, "Jamie", "Cole"),
            "paralegal2": self._make_user("paralegal2", "paralegal2@legalcase.local", Role.PARALEGAL, "Eli", "Grant"),
            "client": self._make_user("client", "client@legalcase.local", Role.CLIENT, "Taylor", "Morgan"),
        }
        users["admin"].is_staff = True
        users["admin"].is_superuser = True
        users["admin"].save(update_fields=["is_staff", "is_superuser"])
        return users

    def _practice_areas(self):
        names = [
            ("Employment", "Workplace investigations and employment disputes."),
            ("Commercial Litigation", "Contract and commercial claims."),
            ("Privacy Compliance", "Data protection and regulatory response."),
            ("Corporate", "Governance and transaction support."),
            ("Real Estate", "Leasing, property, and land use matters."),
        ]
        return [
            PracticeArea.objects.update_or_create(name=name, defaults={"description": description, "active": True})[0]
            for name, description in names
        ]

    def _clients(self, users):
        names = [
            ("Taylor Morgan", "person", "client@legalcase.local", "active", "clear"),
            ("Northstar BioSystems", "organization", "legal+northstar@example.test", "active", "review_required"),
            ("Riverbend Logistics", "organization", "legal+riverbend@example.test", "active", "clear"),
            ("Harper Quinn", "person", "harper.quinn@example.test", "prospect", "not_checked"),
            ("CivicGrid Analytics", "organization", "legal+civicgrid@example.test", "active", "clear"),
            ("Lena Ortiz", "person", "lena.ortiz@example.test", "active", "clear"),
            ("Orbital Foods Ltd", "organization", "legal+orbital@example.test", "inactive", "clear"),
            ("Westport Arts Foundation", "organization", "legal+westport@example.test", "active", "review_required"),
            ("Noah Patel", "person", "noah.patel@example.test", "prospect", "not_checked"),
            ("Maple Street Holdings", "organization", "legal+maple@example.test", "active", "clear"),
            ("Evelyn Brooks", "person", "evelyn.brooks@example.test", "active", "conflict_found"),
            ("Brightline Robotics", "organization", "legal+brightline@example.test", "active", "clear"),
        ]
        clients = []
        for index, (name, client_type, email, status, conflict) in enumerate(names):
            client, _ = Client.objects.update_or_create(
                contact_email=email,
                defaults={
                    "name": name,
                    "client_type": client_type,
                    "phone": f"+1-555-010{index:02d}",
                    "address": f"{100 + index} Market Street\nSuite {index + 1}\nDemo City",
                    "status": status,
                    "conflict_status": conflict,
                    "conflict_notes": "Related-party review documented in intake memo."
                    if conflict == "review_required"
                    else "No known conflicts in mock records.",
                    "portal_user": users["client"] if index == 0 else None,
                },
            )
            clients.append(client)
        return clients

    def _matters(self, users, areas, clients):
        statuses = [
            Matter.Status.OPEN,
            Matter.Status.CONFLICT_REVIEW,
            Matter.Status.OPEN,
            Matter.Status.INTAKE,
            Matter.Status.ON_HOLD,
            Matter.Status.CLOSED,
            Matter.Status.ARCHIVED,
            Matter.Status.OPEN,
            Matter.Status.CONFLICT_REVIEW,
            Matter.Status.OPEN,
            Matter.Status.CLOSED,
            Matter.Status.OPEN,
            Matter.Status.INTAKE,
            Matter.Status.OPEN,
            Matter.Status.ON_HOLD,
            Matter.Status.ARCHIVED,
            Matter.Status.OPEN,
            Matter.Status.CONFLICT_REVIEW,
        ]
        matters = []
        today = timezone.localdate()
        for i in range(18):
            client = clients[i % len(clients)]
            status = statuses[i]
            if client.conflict_status == Client.ConflictStatus.CONFLICT_FOUND and status == Matter.Status.OPEN:
                status = Matter.Status.CONFLICT_REVIEW
            matter = Matter.objects.create(
                title=f"{client.name} matter {i + 1}: {'Intake review' if status == Matter.Status.INTAKE else areas[i % len(areas)].name}",
                client=client,
                practice_area=areas[i % len(areas)],
                lead_attorney=users["attorney"] if i % 3 != 0 else users["attorney2"],
                assigned_paralegal=users["paralegal"] if i % 2 == 0 else users["paralegal2"],
                status=status,
                sensitivity=Matter.Sensitivity.HIGHLY_CONFIDENTIAL if i % 5 == 0 else Matter.Sensitivity.CONFIDENTIAL,
                description=(
                    "Mock legal matter containing client PII, strategy metadata, document review, "
                    "deadline management, and client portal communication."
                ),
                intake_summary="Initial intake completed with conflict metadata, key facts, and next action.",
                opened_on=today - timedelta(days=45 + i) if status not in [Matter.Status.INTAKE, Matter.Status.CONFLICT_REVIEW] else None,
                target_resolution_date=today + timedelta(days=15 + i * 3),
                closed_on=today - timedelta(days=8) if status in [Matter.Status.CLOSED, Matter.Status.ARCHIVED] else None,
                archived_at=timezone.now() - timedelta(days=1) if status == Matter.Status.ARCHIVED else None,
            )
            if i % 4 == 0:
                matter.delegated_staff.add(users["paralegal2"])
            matters.append(matter)
            AuditLog.objects.create(
                actor=users["admin"],
                action="seed.matter",
                object_type="Matter",
                object_id=str(matter.pk),
                matter=matter,
                client=client,
                metadata={"status": status},
            )
        return matters

    def _documents(self, users, matters):
        categories = list(Document.Category.values)
        visibilities = [
            Document.Visibility.INTERNAL_ONLY,
            Document.Visibility.PRIVILEGED,
            Document.Visibility.CLIENT_SHARED,
            Document.Visibility.PUBLIC_FILING,
        ]
        documents = []
        for i in range(60):
            matter = matters[i % len(matters)]
            visibility = visibilities[i % len(visibilities)]
            doc = Document.objects.create(
                matter=matter,
                title=f"{matter.client.name} document {i + 1}",
                category=categories[i % len(categories)],
                visibility=visibility,
                tags="intake,review" if i % 2 == 0 else "deadline,client",
                created_by=users["paralegal"] if i % 2 == 0 else users["attorney"],
            )
            self._version(doc, 1, users["paralegal"], f"Seeded mock content for {doc.title} version 1.")
            if i % 3 == 0:
                self._version(doc, 2, users["attorney"], f"Attorney revised mock content for {doc.title} version 2.")
            documents.append(doc)
        return documents

    def _version(self, document, version, user, content):
        filename = f"matter-{document.matter_id}-document-{document.id}-v{version}.txt"
        file_content = ContentFile(content.encode("utf-8"), name=filename)
        DocumentVersion.objects.create(
            document=document,
            version_number=version,
            file=file_content,
            original_filename=filename,
            content_type="text/plain",
            size=len(content.encode("utf-8")),
            uploaded_by=user,
            notes="Seeded version",
        )

    def _tasks(self, users, matters):
        today = timezone.localdate()
        assignees = [users["attorney"], users["attorney2"], users["paralegal"], users["paralegal2"]]
        statuses = list(Task.Status.values)
        priorities = list(Task.Priority.values)
        for i in range(40):
            matter = matters[i % len(matters)]
            Task.objects.create(
                matter=matter,
                title=f"Task {i + 1}: {'Client follow-up' if i % 4 == 0 else 'Document review'}",
                assignee=assignees[i % len(assignees)],
                priority=priorities[i % len(priorities)],
                status=statuses[i % len(statuses)],
                deadline=today + timedelta(days=(i % 18) - 3),
                notes="Mock workflow task with privilege-aware matter context.",
                client_visible=i % 5 == 0,
                created_by=users["attorney"],
            )

    def _deadlines(self, users, matters):
        today = timezone.localdate()
        staff = [users["attorney"], users["attorney2"], users["paralegal"], users["paralegal2"]]
        for i in range(20):
            status = Deadline.Status.UPCOMING
            due = today + timedelta(days=i - 5)
            if due < today and i % 2 == 0:
                status = Deadline.Status.MISSED
            Deadline.objects.create(
                matter=matters[i % len(matters)],
                title=f"Deadline {i + 1}: {'Filing' if i % 2 == 0 else 'Client response'}",
                due_date=due,
                reminder_days=7 if i % 3 else 3,
                responsible_user=staff[i % len(staff)],
                status=status,
                notes="Seeded court or compliance deadline.",
            )

    def _notes_and_messages(self, users, matters):
        for i in range(18):
            matter = matters[i % len(matters)]
            PrivilegedNote.objects.create(
                matter=matter,
                author=users["attorney"] if i % 2 == 0 else users["attorney2"],
                body=f"Privileged strategy note {i + 1}: mock attorney work product and legal risk assessment.",
            )
        for i in range(18):
            matter = matters[i % len(matters)]
            status = ClientMessage.Status.APPROVED if i % 3 else ClientMessage.Status.DRAFT
            ClientMessage.objects.create(
                matter=matter,
                author=users["paralegal"] if i % 2 else users["attorney"],
                body=f"Client communication {i + 1}: status update and requested follow-up for the matter.",
                status=status,
                approved_by=users["attorney"] if status == ClientMessage.Status.APPROVED else None,
                approved_at=timezone.now() if status == ClientMessage.Status.APPROVED else None,
            )

    def _retention(self, users, areas):
        RetentionSetting.objects.update_or_create(
            name="Default matter retention",
            defaults={"retention_years": 7, "legal_hold": False, "updated_by": users["admin"]},
        )
        RetentionSetting.objects.update_or_create(
            name="Litigation hold",
            defaults={
                "practice_area": areas[1],
                "retention_years": 10,
                "legal_hold": True,
                "notes": "Preserve records while litigation is active.",
                "updated_by": users["admin"],
            },
        )
