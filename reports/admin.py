from django.contrib import admin
from .models import SavedReport

@admin.register(SavedReport)
class SavedReportAdmin(admin.ModelAdmin):
    list_display = ("name", "dataset", "period", "shared", "created_by", "updated_at")
    list_filter = ("dataset", "shared")
    search_fields = ("name", "description")
