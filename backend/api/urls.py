from django.urls import path
from .views import analyze, unknowns
app_name = 'api'
urlpatterns = [
    path('analysis',analyze),
    path('unknowns', unknowns),
]