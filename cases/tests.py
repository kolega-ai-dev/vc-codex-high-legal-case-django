import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.base import ContentFile
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import APIKey, AuditLog, Client, Document, DocumentVersion, Matter, PracticeArea, PrivilegedNote, Role


User = get_user_model()
TEST_MEDIA_ROOT = tempfile.mkdtemp(prefix="legalcase-test-media-")


@override_settings(MEDIA_ROOT=TEST_MEDIA_ROOT, ALLOWED_HOSTS=["testserver", "localhost"])
class AuthorizationWorkflowTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(TEST_MEDIA_ROOT, ignore_errors=True)

    @classmethod
    def setUpTestData(cls):
        cls.admin = cls._user("admin", Role.FIRM_ADMIN)
        cls.attorney = cls._user("attorney", Role.ATTORNEY)
        cls.other_attorney = cls._user("other", Role.ATTORNEY)
        cls.paralegal = cls._user("paralegal", Role.PARALEGAL)
        cls.client_user = cls._user("client", Role.CLIENT)

        cls.area = PracticeArea.objects.create(name="Commercial Litigation", active=True)
        cls.client_record = Client.objects.create(
            name="Demo Client",
            client_type=Client.ClientType.PERSON,
            contact_email="client@example.test",
            status=Client.Status.ACTIVE,
            conflict_status=Client.ConflictStatus.CLEAR,
            portal_user=cls.client_user,
        )
        cls.matter = Matter.objects.create(
            title="Assigned matter",
            client=cls.client_record,
            practice_area=cls.area,
            lead_attorney=cls.attorney,
            assigned_paralegal=cls.paralegal,
            status=Matter.Status.OPEN,
            sensitivity=Matter.Sensitivity.CONFIDENTIAL,
            description="Matter description",
        )
        cls.archived = Matter.objects.create(
            title="Archived matter",
            client=cls.client_record,
            practice_area=cls.area,
            lead_attorney=cls.attorney,
            assigned_paralegal=cls.paralegal,
            status=Matter.Status.ARCHIVED,
            sensitivity=Matter.Sensitivity.CONFIDENTIAL,
            description="Archived description",
        )
        cls.internal_doc = cls._document("Privileged strategy", Document.Visibility.PRIVILEGED)
        cls.shared_doc = cls._document("Shared filing", Document.Visibility.CLIENT_SHARED)
        PrivilegedNote.objects.create(matter=cls.matter, author=cls.attorney, body="legal strategy should stay internal")

    @classmethod
    def _user(cls, username, role):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@example.test",
            password="DemoPass123!",
            first_name=username.title(),
            last_name="User",
            is_active=True,
        )
        user.profile.role = role
        user.profile.save(update_fields=["role"])
        return user

    @classmethod
    def _document(cls, title, visibility):
        doc = Document.objects.create(
            matter=cls.matter,
            title=title,
            category=Document.Category.EVIDENCE,
            visibility=visibility,
            created_by=cls.attorney,
        )
        DocumentVersion.objects.create(
            document=doc,
            version_number=1,
            file=ContentFile(b"mock legal file", name=f"{title}.txt"),
            original_filename=f"{title}.txt",
            content_type="text/plain",
            size=15,
            uploaded_by=cls.attorney,
        )
        return doc

    def test_client_portal_hides_privileged_notes_and_internal_documents(self):
        self.client.force_login(self.client_user)
        response = self.client.get(reverse("matter_detail", args=[self.matter.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Shared filing")
        self.assertNotContains(response, "Privileged strategy")
        self.assertNotContains(response, "legal strategy should stay internal")

    def test_client_cannot_download_privileged_document_but_can_download_shared_document(self):
        self.client.force_login(self.client_user)
        internal_version = self.internal_doc.latest_version()
        shared_version = self.shared_doc.latest_version()

        denied = self.client.get(reverse("document_download", args=[internal_version.pk]))
        self.assertEqual(denied.status_code, 403)

        allowed = self.client.get(reverse("document_download", args=[shared_version.pk]))
        self.assertEqual(allowed.status_code, 200)
        self.assertTrue(AuditLog.objects.filter(action="document.download", object_id=str(self.shared_doc.pk)).exists())

    def test_attorney_is_scoped_to_assigned_matters(self):
        self.client.force_login(self.other_attorney)
        response = self.client.get(reverse("matter_detail", args=[self.matter.pk]))
        self.assertEqual(response.status_code, 404)

    def test_archived_matter_read_only_for_attorney_but_editable_by_admin(self):
        self.client.force_login(self.attorney)
        response = self.client.get(reverse("matter_update", args=[self.archived.pk]))
        self.assertEqual(response.status_code, 403)

        self.client.force_login(self.admin)
        response = self.client.get(reverse("matter_update", args=[self.archived.pk]))
        self.assertEqual(response.status_code, 200)

    def test_invalid_matter_transition_is_rejected(self):
        self.client.force_login(self.attorney)
        response = self.client.post(reverse("matter_status_update", args=[self.matter.pk]), {"status": Matter.Status.ARCHIVED})
        self.assertEqual(response.status_code, 302)
        self.matter.refresh_from_db()
        self.assertEqual(self.matter.status, Matter.Status.OPEN)

    def test_api_key_respects_client_scope(self):
        key, raw = APIKey.create_key(owner=self.client_user, name="Client portal API")
        response = self.client.get(reverse("api_matters"), HTTP_X_API_KEY=raw)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["matters"]), 2)

        response = self.client.get(reverse("api_matter_documents", args=[self.matter.pk]), HTTP_X_API_KEY=raw)
        self.assertEqual(response.status_code, 200)
        titles = {item["title"] for item in response.json()["documents"]}
        self.assertEqual(titles, {"Shared filing"})
