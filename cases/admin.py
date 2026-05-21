from django.contrib import admin

from . import models


for model in [
    models.UserProfile,
    models.UserInvite,
    models.PracticeArea,
    models.RetentionSetting,
    models.Client,
    models.Matter,
    models.Document,
    models.DocumentVersion,
    models.Task,
    models.Deadline,
    models.PrivilegedNote,
    models.ClientMessage,
    models.AuditLog,
    models.Notification,
    models.APIKey,
    models.IntegrationWebhook,
]:
    admin.site.register(model)
