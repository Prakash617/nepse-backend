from django.contrib import admin

from apps.paper_trading.models import PaperAccount, PaperOrder, PaperPosition, PaperTrade

admin.site.register(PaperAccount)
admin.site.register(PaperPosition)
admin.site.register(PaperOrder)
admin.site.register(PaperTrade)
