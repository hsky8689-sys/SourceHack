from django.urls import path
from .views import analyze, docs, unknowns
app_name = 'api'
urlpatterns = [
    path('analysis',analyze),
    path('unknowns', unknowns),
    path('docs', docs),
]