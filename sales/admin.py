from django.contrib import admin
from . import models as m

@admin.register(m.Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ("code", "name", "customer_type", "country", "currency", "is_active")
    list_filter = ("customer_type", "country", "is_active")
    search_fields = ("name", "code", "contact_person", "email")

class LineInline(admin.TabularInline):
    model = m.OrderLine
    extra = 0

@admin.register(m.Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = ("code", "customer", "status", "week_start", "destination")
    list_filter = ("status", "week_start")
    search_fields = ("code", "customer__name", "customer_po")
    inlines = [LineInline]


class PriceItemInline(admin.TabularInline):
    model = m.PriceListItem
    extra = 0

@admin.register(m.PriceList)
class PriceListAdmin(admin.ModelAdmin):
    list_display = ("name", "customer", "customer_type", "currency", "valid_from", "valid_to", "is_active")
    inlines = [PriceItemInline]

class StandingLineInline(admin.TabularInline):
    model = m.StandingOrderLine
    extra = 0

@admin.register(m.StandingOrder)
class StandingOrderAdmin(admin.ModelAdmin):
    list_display = ("code", "customer", "day_no", "every_weeks", "first_week", "last_week", "is_active")
    inlines = [StandingLineInline]
