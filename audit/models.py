from django.conf import settings
from django.db import models

class AuditLog(models.Model):
    LIST = ["at", "user", "action", "model_name", "object_repr", "reason", "changes"]
    at = models.DateTimeField(auto_now_add=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=10)
    model_name = models.CharField(max_length=60)
    object_id = models.CharField(max_length=20)
    object_repr = models.CharField(max_length=200)
    reason = models.TextField(blank=True)
    changes = models.TextField(blank=True)
    class Meta: ordering = ["-at"]
    def __str__(self): return f"{self.action} {self.model_name} {self.object_repr}"
