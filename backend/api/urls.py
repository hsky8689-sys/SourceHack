from django.urls import path
from .views import analyze, docs, quota, tree, unknowns
app_name = 'api'
urlpatterns = [
    path('analysis',analyze),
    path('unknowns', unknowns),
    path('docs', docs),
    path('tree', tree),
    path('quota', quota),
]